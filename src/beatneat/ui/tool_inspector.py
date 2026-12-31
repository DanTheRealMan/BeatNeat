"""What a tool shows beside its results: the selected row in full, or its picture.

0.9.9: moved out of ``tool_run.py`` (which still offers every name). ``WhyInspector`` is the
redesigned pages' detail pane: why this change, in plain words, with the technical facts folded.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from html import escape

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, QRect, QSize, Qt
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui import review_messages as labels
from beatneat.ui.focus_order import stop_while_it_scrolls
from beatneat.ui.home_running import ElidedLabel
from beatneat.ui.table_fit import TableFit, explain_cut_titles
from beatneat.ui.tool_model import Change, ToolRow, Why
from beatneat.ui.wrapping_row import WrappingRowLayout


class ToolPicturePanel(QWidget):
    """A selected result and optional table decoration, using only data from the audit."""

    # The widths of the results beside the pictures. None: as on every tool page.
    results_fit: TableFit | None = None

    def release(self) -> None:
        """Release controls scoped outside this widget before the page replaces it."""

    def show_row(self, row: ToolRow | None) -> None:
        raise NotImplementedError

    def decorate_row(self, row: ToolRow, cells: Sequence[QTableWidgetItem]) -> None:
        """Optional thumbnails or other decorations for the check, value and Why cells."""


def tool_results_with_detail(table: QTableView) -> QSplitter:
    """Show the selected result beside a tool's table without reading beyond its model."""

    splitter = QSplitter(Qt.Orientation.Horizontal)
    splitter.setChildrenCollapsible(False)
    splitter.addWidget(table)
    table.setTabKeyNavigation(False)  # Tab leaves the list; the arrow keys go through it
    details = QPlainTextEdit()
    details.setObjectName("toolRunDetails")
    details.setAccessibleName(labels.TOOL_RUN_SELECTED_DETAIL())
    details.setReadOnly(True)
    details.setPlaceholderText(labels.TOOL_RUN_SELECT_ROW())
    splitter.addWidget(details)
    splitter.setStretchFactor(0, 2)
    splitter.setStretchFactor(1, 1)
    splitter.setSizes([800, 400])

    def show_selected() -> None:
        model, selection = table.model(), table.selectionModel().selectedRows()
        if model is None or not selection:
            details.clear()
            return
        facts = []
        for column in range(model.columnCount()):
            value = model.data(model.index(selection[0].row(), column))
            header = model.headerData(column, Qt.Orientation.Horizontal)
            if value:
                facts.append(f"{header}\n{value}")
        details.setPlainText("\n\n".join(facts))

    table.selectionModel().selectionChanged.connect(show_selected)
    return splitter


@dataclass(frozen=True, slots=True)
class InspectorAction:
    """A button under the detail pane, such as Play or Show in Library."""

    text: str
    run: Callable[[], object]
    tooltip: str = ""
    enabled: bool = True


class _Facts(QWidget):
    """Names beside their values, one pair to a line; a long value wraps."""

    def __init__(self, name: str) -> None:
        super().__init__()
        self.setObjectName(name)
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(10)
        self._grid.setVerticalSpacing(4)
        self._grid.setColumnStretch(1, 1)
        self.pairs: list[tuple[QLabel, QLabel]] = []

    def show_pairs(self, pairs: Sequence[tuple[str, str | Change]]) -> None:
        for row, (name, value) in enumerate(pairs):
            if row == len(self.pairs):
                key, words = QLabel(), QLabel()
                key.setObjectName("toolPageWhyKey")
                key.setTextFormat(Qt.TextFormat.PlainText)
                key.setWordWrap(True)
                words.setObjectName("toolPageWhyValue")
                words.setWordWrap(True)
                words.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                self._grid.addWidget(key, row, 0, Qt.AlignmentFlag.AlignTop)
                self._grid.addWidget(words, row, 1, Qt.AlignmentFlag.AlignTop)
                self.pairs.append((key, words))
            key, words = self.pairs[row]
            key.setText(name)
            if isinstance(value, Change):
                words.setTextFormat(Qt.TextFormat.RichText)
                words.setText(_change_markup(value))
                words.setAccessibleName(f"{name}: {value.spoken()}")
            else:
                words.setTextFormat(Qt.TextFormat.PlainText)
                words.setText(value)
                words.setAccessibleName(f"{name}: {value}")
            key.show()
            words.show()
        for key, words in self.pairs[len(pairs) :]:
            key.hide()
            words.hide()
        self.setVisible(bool(pairs))


class _ComparisonDelegate(QStyledItemDelegate):
    """Size song rows using the space left for text after the theme's padding."""

    def sizeHint(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        size = super().sizeHint(option, index)
        widget = option.widget
        if widget is None or option.rect.width() <= 0:
            return size
        shown = QStyleOptionViewItem(option)
        self.initStyleOption(shown, index)
        shown.rect.setHeight(size.height())
        style = widget.style()
        box = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, shown, widget)
        margin = style.pixelMetric(QStyle.PixelMetric.PM_FocusFrameHMargin, shown, widget) + 1
        room = QRect(0, 0, max(1, box.width() - 2 * margin), size.height())
        needed = shown.fontMetrics.boundingRect(room, int(Qt.TextFlag.TextWordWrap), shown.text)
        size.setHeight(size.height() + max(0, needed.height() - box.height()))
        return size


class WhyInspector(QFrame):
    """The selected result: its name and file, the values now and after, why, and what is next."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("toolPageWhy")
        self.setAccessibleName(labels.TOOL_RUN_SELECTED_DETAIL())
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setObjectName("toolPageWhyScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        # Its words take no focus: a long text needs a stop to be scrolled from.
        scroll.setAccessibleName(labels.TOOL_RUN_SELECTED_DETAIL())
        stop_while_it_scrolls(scroll)
        outer.addWidget(scroll)
        body = QWidget()
        body.setObjectName("toolPageWhyBody")
        scroll.setWidget(body)
        column = QVBoxLayout(body)
        column.setContentsMargins(12, 10, 12, 12)
        column.setSpacing(8)
        self.heading = _text("toolPageWhyHeading")
        column.addWidget(self.heading)
        self.title = _text("toolPageWhyTitle")
        column.addWidget(self.title)
        self.path = ElidedLabel("toolPageWhyPath", style="mono", mode=Qt.TextElideMode.ElideMiddle)
        column.addWidget(self.path)
        self.changes = _Facts("toolPageWhyChanges")
        column.addWidget(self.changes)
        self.text = _text("toolPageWhyText")
        column.addWidget(self.text)
        self.comparison = QTableWidget()
        self.comparison.setObjectName("toolPageWhyComparison")
        self.comparison.setAccessibleName(labels.TOOL_RUN_SELECTED_DETAIL())
        self.comparison.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        self.comparison.setTabKeyNavigation(False)
        self.comparison.verticalHeader().hide()
        # As the inspector narrows a song's length can wrap below its title.
        self.comparison.setItemDelegate(_ComparisonDelegate(self.comparison))
        self.comparison.verticalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.comparison.horizontalHeader().setStretchLastSection(False)
        self.comparison.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.comparison.horizontalHeader().setMinimumSectionSize(150)
        explain_cut_titles(self.comparison.horizontalHeader())
        self.comparison.setMinimumHeight(160)
        column.addWidget(self.comparison)
        self.facts = _Facts("toolPageWhyFacts")
        column.addWidget(self.facts)
        self.note = _text("toolPageWhyNote")
        column.addWidget(self.note)
        self.more_button = QPushButton(labels.TOOL_PAGE_WHY_MORE())
        self.more_button.setObjectName("toolPageWhyMore")
        self.more_button.setProperty("kind", "quiet")
        self.more_button.setProperty("actionIcon", "none")
        self.more_button.setCheckable(True)
        column.addWidget(self.more_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.technical = _Facts("toolPageWhyTechnical")
        column.addWidget(self.technical)
        self.more_button.toggled.connect(self._fold)
        self._buttons = QWidget()
        self._buttons.setObjectName("toolPageWhyActions")
        self._button_row = WrappingRowLayout(self._buttons)
        self._button_row.setContentsMargins(0, 0, 0, 0)
        self._button_row.setSpacing(8)
        self.buttons: list[QPushButton] = []
        column.addWidget(self._buttons)
        column.addStretch(1)
        self.why: Why | None = None
        self.show_why(None)

    def sizeHint(self) -> QSize:
        # Its own scroll bar shows a long text: the page never grows for it.
        return QSize(290, 170)

    def show_why(
        self,
        why: Why | None,
        actions: Sequence[InspectorAction] = (),
        *,
        writes: bool = True,
    ) -> None:
        """Show one result, or what to do when none is selected."""

        self.why = why
        self.heading.setText(labels.TOOL_PAGE_WHY() if writes else labels.TOOL_PAGE_WHY_READ())
        self.title.setText(labels.TOOL_PAGE_WHY_EMPTY() if why is None else why.title)
        self.title.setProperty("empty", why is None)
        self.path.set_path(why.path if why else "")
        self.path.setVisible(bool(why and why.path))
        for label, words in (
            (self.text, why.text if why else ""),
            (self.note, why.note if why else ""),
        ):
            label.setText(words)
            label.setVisible(bool(words))
        self.changes.show_pairs(why.changes if why else ())
        self._compare(why)
        self.facts.show_pairs(why.facts if why else ())
        technical = why.technical if why else ()
        self.technical.show_pairs(technical)
        self.more_button.setVisible(bool(technical))
        self._fold(self.more_button.isChecked())
        self._show_actions(actions if why is not None else ())

    def _compare(self, why: Why | None) -> None:
        table = self.comparison
        table.clear()
        table.setRowCount(0)
        if not why or not why.comparison:
            table.hide()
            return
        table.setAccessibleName(why.comparison_name)
        table.setColumnCount(len(why.comparison))
        table.setRowCount(max(len(lines) for _, lines in why.comparison))
        for column, (name, lines) in enumerate(why.comparison):
            header = QTableWidgetItem(name)
            header.setToolTip(name)
            table.setHorizontalHeaderItem(column, header)
            for index, line in enumerate(lines):
                cell = QTableWidgetItem(line)
                cell.setToolTip(line)
                table.setItem(index, column, cell)
        table.show()
        table.scrollToTop()

    def _fold(self, shown: bool) -> None:
        self.technical.setVisible(shown and bool(self.why and self.why.technical))

    def _show_actions(self, actions: Sequence[InspectorAction]) -> None:
        for button in self.buttons:
            self._button_row.removeWidget(button)
            button.hide()
            button.setParent(None)
            button.deleteLater()
        self.buttons = []
        for action in actions:
            button = QPushButton(action.text)
            button.setObjectName("toolPageWhyAction")
            button.setProperty("actionIcon", "none")
            button.setToolTip(action.tooltip)
            button.setEnabled(action.enabled)
            button.clicked.connect(lambda _checked=False, run=action.run: run())
            self._button_row.addWidget(button)
            QWidget.setTabOrder([self.more_button, *self.buttons][-1], button)
            self.buttons.append(button)
        self._buttons.setVisible(bool(self.buttons))


def _change_markup(change: Change) -> str:
    """The value now struck through and the value after in bold (data, escaped)."""

    after = f"<b>{escape(change.shown_after())}</b>"
    return f"<s>{escape(change.now)}</s> → {after}" if change.now else f"→ {after}"


def _text(name: str) -> QLabel:
    label = QLabel()
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


__all__ = ["InspectorAction", "ToolPicturePanel", "WhyInspector", "tool_results_with_detail"]
