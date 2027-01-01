"""The Apply Changes window's summary widgets (0.8.65, design A, "Summary first").

``ApplySummaryView`` shows an ``ApplySummary`` (``ui/apply_summary.py``) under the write band:
the two ranked charts (Changes by kind, Fields changed most), Most changes with its Albums and
Artists toggle, Needs care, and "Show every change", which opens ``ChangeList`` below: every
change in pages of 50 (the shared ``PageControls``), with a search and the kind filters. The
bars are the Genre explorer's ranked bars (``ui/style_bars``) in the chart colours (indigo, pink,
lime; never amber, which is for what writes). Only the rows of the shown page are table items,
so a 2,000-file Apply opens as fast as a small one; while the list of a batch of
``CHART_FOLD_FILES`` files or more is open the two charts fold, and their counts are the list's
kind filters.

A list of more than ``PROJECT_IN_PLACE_ROWS`` changes is searched, filtered and sorted off the
window's thread (``project_changes`` over the immutable rows; the latest request wins), so
typing in the search stays smooth at 2,000 files. The table's accessible description reads the
shown page ("Changes 1-50 of 6,000, page 1 of 120: ..."), never every change.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Final

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui import review_messages as words
from beatneat.ui.apply_summary import (
    KIND_LABELS,
    ApplySummary,
    CareLine,
    ChangeDetail,
    Ranked,
    Rest,
)
from beatneat.ui.genres_time_style import tokens_of
from beatneat.ui.messages_tools_shared import TOOL_PAGE_FIND_CHANGE
from beatneat.ui.page_controls import PageControls
from beatneat.ui.search_clear import enable_search_clear
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.style_bars import StyleBars
from beatneat.ui.tool_choices import ResponsiveChoice

EMPTY_VALUE: Final = "—"
# The list's page size (the design) and from how many files the charts fold while it is open.
PAGE_SIZE: Final = 50
CHART_FOLD_FILES: Final = 500
# What the summary and the write button say while a large batch's changes are counted.
COUNTING_CHANGES: Final = words.DIALOG_COUNTING.text
# How long the search waits after the last key before it filters.
SEARCH_DELAY_MS: Final = 150
# A list of up to this many changes is searched, filtered and sorted in place; a longer one off
# the window's thread.
PROJECT_IN_PLACE_ROWS: Final = 400
# The chart colours (theme tokens): indigo, pink and lime.
KIND_COLOUR: Final = "chart_1"
FIELD_COLOUR: Final = "chart_2"
GROUP_COLOUR: Final = "chart_3"


def _label(text: str, name: str, *, wrap: bool = True) -> QLabel:
    label = QLabel(text)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(wrap)
    return label


def _plural(count: int, word: str, plural: str | None = None) -> str:
    return f"{count:,} {word if count == 1 else (plural or word + 's')}"


class RankedBars(StyleBars):
    """A ranked chart: a name, its count and a bar per row (the Genre explorer's bars), in one
    chart colour; its accessible description names the unit ("Tags: 46 files")."""

    def __init__(self, unit: str, colour: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("applySummaryBars")
        self._unit = unit
        self._colour = colour

    def set_ranked(
        self, items: Sequence[Ranked], label: Callable[[Ranked], str] | None = None
    ) -> None:
        colour = QColor(tokens_of(self)[self._colour])
        words = label or (lambda item: item.label)
        rows = [(words(item), item.count, colour) for item in items]
        self.set_rows(rows)
        self.setAccessibleDescription(
            ", ".join(f"{name}: {_plural(count, self._unit)}" for name, count, _c in rows)
        )


class SummaryCard(QFrame):
    """One card of the summary: its title, a note under it and its body."""

    def __init__(self, title: str, note: str, name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("applySummaryCard")
        self.setAccessibleName(title)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)
        heading = QHBoxLayout()
        heading.setSpacing(12)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        self.title = _label(title, "applySummaryCardTitle")
        titles.addWidget(self.title)
        self.note = _label(note, "applySummaryCardNote")
        titles.addWidget(self.note)
        heading.addLayout(titles, 1)
        self.heading = heading
        layout.addLayout(heading)
        self.body = QVBoxLayout()
        self.body.setSpacing(4)
        layout.addLayout(self.body)
        # A card beside a taller one keeps its rows together at the top.
        layout.addStretch(1)
        self.setProperty("card", name)


def rest_text(rest: Rest, *, what: str, unit: str) -> str:
    """'4 more fields · 22 changes', '3 other albums · 6 files · 21 changes'."""

    if not rest.entries:
        return ""
    parts = [
        f"{rest.entries:,} {'more' if what == 'field' else 'other'} {what}"
        + ("" if rest.entries == 1 else "s")
    ]
    if rest.files:
        parts.append(_plural(rest.files, "file"))
    parts.append(_plural(rest.count, unit))
    return " · ".join(parts)


class CareList(QWidget):
    """Needs care: one line per thing that follows the write (bold title, detail under it)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("applyCareList")
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(8)
        self.lines: list[tuple[QLabel, QLabel]] = []

    def set_lines(self, lines: Sequence[CareLine], *, compact: bool = False) -> None:
        for title, detail in self.lines:
            title.deleteLater()
            detail.deleteLater()
        self.lines = []
        for line in lines:
            title = _label(line.title, "applyCareTitle")
            detail = _label(line.detail, "applyCareDetail")
            title.setProperty("care", line.kind)
            if compact:
                title.setText(f"{line.title} · {line.detail}")
                detail.hide()
            self._layout.addWidget(title)
            self._layout.addWidget(detail)
            self.lines.append((title, detail))
        self.setVisible(bool(lines))

    def texts(self) -> list[str]:
        return [title.text() for title, _detail in self.lines]


# Display labels can collide. The hidden track column also changes the visible indexes.
_COLUMNS: Final = (
    ("track", words.TRACK),
    ("field", words.FIELD),
    ("before", words.NOW),
    ("after", words.AFTER),
)


def fill_change_table(
    table: QTableWidget, rows: Sequence[ChangeDetail], *, show_track: bool, heading: str = ""
) -> None:
    """Show ``rows`` (one page) in ``table``: track, field, now (struck through), after.
    ``heading`` (0.9.9) names the first column when its rows are no tracks."""

    headers = [label() for _, label in (_COLUMNS if show_track else _COLUMNS[1:])]
    if show_track and heading:
        headers[0] = heading
    table.setUpdatesEnabled(False)
    try:
        table.clearContents()
        table.setColumnCount(len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.setRowCount(len(rows))
        offset = 1 if show_track else 0
        base = QFont(table.font())
        struck = QFont(base)
        struck.setStrikeOut(True)
        strong = QFont(base)
        strong.setWeight(QFont.Weight.DemiBold)
        for index, row in enumerate(rows):
            # A label two copies share shows its file under it.
            track = f"{row.track}\n{row.place}" if row.place else row.track
            cells = ([track] if show_track else []) + [
                row.field,
                row.before or EMPTY_VALUE,
                row.after or EMPTY_VALUE,
            ]
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setToolTip(row.tooltip or text)
                if column == offset + 1 and row.before is not None and row.field:
                    item.setFont(struck)
                elif column == offset + 2 or (show_track and column == 0):
                    item.setFont(strong)
                item.setData(Qt.ItemDataRole.AccessibleTextRole, f"{headers[column]}: {text}")
                table.setItem(index, column, item)
        fit = getattr(table, "fit_columns", None)
        if callable(fit):
            fit()
        table.resizeRowsToContents()
        fit_table_height(table)
    finally:
        table.setUpdatesEnabled(True)


def fit_table_height(table: QTableWidget) -> None:
    """The table as tall as its rows (the dialog's body scrolls; no maximum of its own)."""

    header = table.horizontalHeader().sizeHint().height()
    rows = sum(table.rowHeight(index) for index in range(table.rowCount()))
    if not table.rowCount():
        rows = table.verticalHeader().defaultSectionSize()
    height = header + rows + 2 * table.frameWidth() + 4
    table.setMinimumHeight(height)
    table.setMaximumHeight(16_777_215)


def detail_text(row: ChangeDetail) -> str:
    """One change as a line ("Afterglow · Neon Atlas · Title: afterglow → Afterglow")."""

    track = f"{row.track} ({row.place})" if row.place else row.track
    field = " · ".join(part for part in (track, row.field) if part)
    return f"{field}: {row.before or EMPTY_VALUE} → {row.after or EMPTY_VALUE}"


def page_description(rows: Sequence[ChangeDetail], *, first: int, total: int, size: int) -> str:
    """The accessible detail of the shown page: where it is in the list, and its changes."""

    if not rows:
        return "No change matches."
    pages = max(1, -(-total // size))
    page = first // size + 1
    head = f"Changes {first + 1:,}-{first + len(rows):,} of {total:,}, page {page:,} of {pages:,}"
    return head + ": " + "; ".join(detail_text(row) for row in rows)


def project_changes(
    rows: Sequence[ChangeDetail], *, kind: str, needle: str, sort: str, descending: bool
) -> tuple[ChangeDetail, ...]:
    """The changes that match the kind filter ("" all) and the search, sorted by the column
    named ``sort`` ("" as they come). Pure: the list runs it off the window's thread."""

    shown = tuple(
        row
        for row in rows
        if (not kind or KIND_LABELS.get(row.kind) == kind) and (not needle or needle in row.search)
    )
    key = _SORT_KEYS.get(sort)
    if key is None:
        return shown
    return tuple(sorted(shown, key=key, reverse=descending))


_SORT_KEYS: Final[dict[str, Callable[[ChangeDetail], str]]] = {
    "track": lambda row: f"{row.track}\x1f{row.place}".casefold(),
    "field": lambda row: row.field.casefold(),
    "before": lambda row: (row.before or "").casefold(),
    "after": lambda row: (row.after or "").casefold(),
}


class ChangeList(QWidget):
    """Every change, a page at a time (see the module): the search, the kind filters, the
    table of the page and the page controls. Sorting by a column sorts every change."""

    shown_changed = Signal()

    def __init__(
        self,
        table: QTableWidget,
        details: Sequence[ChangeDetail],
        kind_counts: Sequence[tuple[str, int]],
        *,
        searchable: bool = True,
        show_track: bool = True,
        heading: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("applyChangeList")
        self.table = table
        self._all = tuple(details)
        self._shown: tuple[ChangeDetail, ...] = self._all
        self._kind = ""
        self._page = 0
        self._page_size = PAGE_SIZE
        self._sort_column = -1
        self._sort_order = Qt.SortOrder.AscendingOrder
        self._sort_name = ""
        # The latest search, filter and sort asked for, and the worker that answers it (a long
        # list only).
        self._request: tuple[str, str, str, bool] = ("", "", "", False)
        self._projector: TaskRunner | None = None
        self._show_track = show_track and any(row.track for row in self._all)
        self._heading = heading
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.search = QLineEdit()
        self.search.setObjectName("applyChangeSearch")
        self.search.setPlaceholderText("Find a track, field or value")
        self.search.setAccessibleName("Find a track, field or value")
        if heading:  # the rows are no tracks
            self.search.setPlaceholderText(TOOL_PAGE_FIND_CHANGE())
            self.search.setAccessibleName(TOOL_PAGE_FIND_CHANGE())
        enable_search_clear(self.search)
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(SEARCH_DELAY_MS)
        self._search_timer.timeout.connect(self._apply_filters)
        self.search.textChanged.connect(lambda _text: self._search_timer.start())
        layout.addWidget(self.search)
        filters = ResponsiveChoice(words.DIR_CHANGE())
        filters.setObjectName("applyKindFilters")
        filter_row = filters.row_layout
        filter_row.setContentsMargins(0, 0, 0, 0)
        filter_row.setSpacing(6)
        self.filter_group = QButtonGroup(self)
        self.filter_group.setExclusive(True)
        self.filter_buttons = filters.buttons
        for key, label, count in (
            ("", words.TOOLS_LIST_ALL(), len(self._all)),
            *((label, label, count) for label, count in kind_counts),
        ):
            button = QPushButton(f"{label} {count:,}")
            button.setObjectName("applyKindFilter")
            button.setCheckable(True)
            button.setAccessibleName(f"Show {label.lower()} changes: {count:,}")
            button.clicked.connect(lambda _checked=False, value=key: self.set_kind(value))
            self.filter_group.addButton(button)
            filter_row.addWidget(button)
            self.filter_buttons[key] = button
        self.filter_buttons[""].setChecked(True)
        layout.addWidget(filters)
        self.search.setVisible(searchable)
        filters.setVisible(searchable and len(kind_counts) > 1)
        self.filters = filters
        layout.addWidget(table)
        self.empty_label = _label("No change matches.", "applyChangeListEmpty")
        self.empty_label.hide()
        layout.addWidget(self.empty_label)
        # The page controls only when there is more than one page (a short list, such as the
        # guided tour's example, has none).
        self.pages: PageControls | None = None
        if len(self._all) > PAGE_SIZE:
            self.pages = PageControls()
            self.pages.page_requested.connect(self.set_page)
            self.pages.page_size_changed.connect(self._set_page_size)
            layout.addWidget(self.pages)
        header = table.horizontalHeader()
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        header.sectionClicked.connect(self._sort_by)
        self._render()

    # -- what is shown ----------------------------------------------------------------------

    @property
    def shown(self) -> tuple[ChangeDetail, ...]:
        """The changes that match the search and the filter, in their order."""

        return self._shown

    @property
    def page(self) -> int:
        return self._page

    def page_rows(self) -> tuple[ChangeDetail, ...]:
        start = self._page * self._page_size
        return self._shown[start : start + self._page_size]

    def set_kind(self, label: str) -> None:
        """Show one kind's changes ("" every change); its filter is checked."""

        self._kind = label
        button = self.filter_buttons.get(label)
        if button is not None and not button.isChecked():
            button.setChecked(True)
        self.filters.adapt()
        self._apply_filters()

    def set_page(self, page: int) -> None:
        last = max(0, (len(self._shown) - 1) // self._page_size)
        self._page = max(0, min(page, last))
        self._render()

    def _set_page_size(self, size: int) -> None:
        first = self._page * self._page_size
        self._page_size = size
        self._page = first // size
        self._render()

    @property
    def projecting(self) -> bool:
        """Whether a search, filter or sort is being worked out off the window's thread."""

        return self._projector is not None and self._projector.busy

    def _apply_filters(self) -> None:
        self._project()

    def _sort_by(self, column: int) -> None:
        if column == self._sort_column:
            self._sort_order = (
                Qt.SortOrder.DescendingOrder
                if self._sort_order == Qt.SortOrder.AscendingOrder
                else Qt.SortOrder.AscendingOrder
            )
        else:
            self._sort_column = column
            self._sort_order = Qt.SortOrder.AscendingOrder
        columns = _COLUMNS if self._show_track else _COLUMNS[1:]
        self._sort_name = columns[column][0] if 0 <= column < len(columns) else ""
        self._project()

    def _project(self) -> None:
        """Show the changes the search, the filter and the sort ask for: in place for a short
        list, off the window's thread for a long one (the latest request wins)."""

        self._request = (
            self._kind,
            self.search.text().strip().casefold(),
            self._sort_name if self._sort_column >= 0 else "",
            self._sort_order == Qt.SortOrder.DescendingOrder,
        )
        if len(self._all) <= PROJECT_IN_PLACE_ROWS:
            self._show_projection(self._request, self._projection(self._request))
            return
        if self._projector is None:
            self._projector = TaskRunner(self)
            self._projector.succeeded.connect(
                lambda _phase, outcome: self._show_projection(*outcome)
            )
        self._projector.replace_when_idle(self._start_projection)

    def _projection(self, request: tuple[str, str, str, bool]) -> tuple[ChangeDetail, ...]:
        kind, needle, sort, descending = request
        return project_changes(
            self._all, kind=kind, needle=needle, sort=sort, descending=descending
        )

    def _start_projection(self) -> None:
        projector = self._projector
        if projector is None:
            return
        request = self._request
        rows = self._all
        projector.start(
            "project",
            lambda _progress: (
                request,
                project_changes(
                    rows,
                    kind=request[0],
                    needle=request[1],
                    sort=request[2],
                    descending=request[3],
                ),
            ),
        )

    def _show_projection(
        self, request: tuple[str, str, str, bool], shown: tuple[ChangeDetail, ...]
    ) -> None:
        if request != self._request:
            return  # a newer search, filter or sort is on its way
        self._shown = shown
        self._page = 0
        self._render()

    def close_workers(self) -> None:
        """The confirmation closes: an unfinished search's answer is dropped."""

        if self._projector is not None:
            self._projector.close(wait_ms=0)

    def _render(self) -> None:
        rows = self.page_rows()
        fill_change_table(self.table, rows, show_track=self._show_track, heading=self._heading)
        header = self.table.horizontalHeader()
        header.setSortIndicator(self._sort_column, self._sort_order)
        self.table.setVisible(bool(rows))
        # 0.9.10: only a search or a filter can leave no match; a question without a list has
        # nothing to say here.
        self.empty_label.setVisible(not rows and bool(self._all))
        # The page's changes for assistive technology (the panel's own description stays
        # short at a large batch).
        self.table.setAccessibleDescription(
            page_description(
                rows,
                first=self._page * self._page_size,
                total=len(self._shown),
                size=self._page_size,
            )
        )
        if self.pages is not None:
            self.pages.set_state(self._page, self._page_size, len(self._shown))
        self.shown_changed.emit()


class ApplySummaryView(QWidget):
    """The summary under the write band (see the module)."""

    list_toggled = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("applySummaryView")
        self.summary: ApplySummary | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        self.counting_label = _label(words.DIALOG_COUNTING(), "applySummaryCounting")
        layout.addWidget(self.counting_label)
        # The two ranked charts.
        self.charts = QWidget()
        self.charts.setObjectName("applySummaryCharts")
        charts = QHBoxLayout(self.charts)
        charts.setContentsMargins(0, 0, 0, 0)
        charts.setSpacing(16)
        self.kind_card = SummaryCard("Changes by kind", "", "kinds")
        self.kind_bars = RankedBars("files", KIND_COLOUR)
        self.kind_card.body.addWidget(self.kind_bars)
        charts.addWidget(self.kind_card, 1)
        self.field_card = SummaryCard("Fields changed most", "", "fields")
        self.field_bars = RankedBars("changes", FIELD_COLOUR)
        self.field_card.body.addWidget(self.field_bars)
        self.more_fields = _label("", "applySummaryRest")
        self.field_card.body.addWidget(self.more_fields)
        charts.addWidget(self.field_card, 1)
        layout.addWidget(self.charts)
        # Most changes and Needs care.
        self.groups = QWidget()
        self.groups.setObjectName("applySummaryGroups")
        groups = QHBoxLayout(self.groups)
        groups.setContentsMargins(0, 0, 0, 0)
        groups.setSpacing(16)
        self.most_card = SummaryCard(
            "Most changes", "Albums by changes; artists one click away", "most"
        )
        toggle = QWidget()
        toggle.setObjectName("applyGroupToggle")
        toggle_row = QHBoxLayout(toggle)
        toggle_row.setContentsMargins(2, 2, 2, 2)
        toggle_row.setSpacing(2)
        self.group_buttons = QButtonGroup(self)
        self.albums_button = QPushButton("Albums")
        self.artists_button = QPushButton("Artists")
        for button in (self.albums_button, self.artists_button):
            button.setObjectName("applyGroupButton")
            button.setCheckable(True)
            self.group_buttons.addButton(button)
            toggle_row.addWidget(button)
        self.albums_button.setChecked(True)
        self.albums_button.toggled.connect(lambda _on: self._show_groups())
        self.most_card.heading.addWidget(toggle, 0, Qt.AlignmentFlag.AlignTop)
        self.group_toggle = toggle
        self.group_bars = RankedBars("changes", GROUP_COLOUR)
        self.most_card.body.addWidget(self.group_bars)
        self.more_groups = _label("", "applySummaryRest")
        self.most_card.body.addWidget(self.more_groups)
        groups.addWidget(self.most_card, 1)
        self.care_card = SummaryCard("Needs care", "Follows the write; nothing to do", "care")
        self.care = CareList()
        self.care_card.body.addWidget(self.care)
        groups.addWidget(self.care_card, 1)
        layout.addWidget(self.groups)
        for widget in (self.charts, self.groups):
            widget.hide()

    def set_summary(self, summary: ApplySummary) -> None:
        self.summary = summary
        self.counting_label.hide()
        self.kind_card.note.setText(f"Files affected, of {summary.files:,}")
        self.kind_bars.set_ranked(summary.by_kind)
        self.field_card.note.setText(f"Changes, of {summary.changes:,}")
        self.field_bars.set_ranked(summary.by_field)
        self.more_fields.setText(rest_text(summary.more_fields, what="field", unit="change"))
        self.more_fields.setVisible(bool(summary.more_fields.entries))
        if summary.grouped_by_album:
            self.most_card.note.setText("Albums by changes; artists one click away")
            self.group_toggle.show()
        else:
            self.most_card.note.setText("Files by changes")
            self.group_toggle.hide()
        self._show_groups()
        self.care.set_lines(summary.care)
        self.care_card.setVisible(bool(summary.care))
        self.charts.show()
        self.groups.show()

    def _show_groups(self) -> None:
        summary = self.summary
        if summary is None:
            return
        artists = summary.grouped_by_album and self.artists_button.isChecked()
        items, rest = (
            (summary.artists, summary.more_artists)
            if artists
            else (summary.albums, summary.more_albums)
        )

        def words(item: Ranked) -> str:
            secondary = f" · {item.secondary}" if item.secondary and not artists else ""
            files = f" · {_plural(item.files, 'file')}" if summary.grouped_by_album else ""
            return f"{item.label}{secondary}{files}"

        self.group_bars.set_ranked(items, words)
        what = "artist" if artists else "album" if summary.grouped_by_album else "file"
        self.more_groups.setText(rest_text(rest, what=what, unit="change"))
        self.more_groups.setVisible(bool(rest.entries))

    def fold_charts(self, folded: bool) -> None:
        """At a large batch, the charts fold while the list is open."""

        if self.summary is not None:
            self.charts.setVisible(not folded)


__all__ = [
    "CHART_FOLD_FILES",
    "COUNTING_CHANGES",
    "PAGE_SIZE",
    "PROJECT_IN_PLACE_ROWS",
    "ApplySummaryView",
    "CareList",
    "ChangeList",
    "RankedBars",
    "SummaryCard",
    "detail_text",
    "fill_change_table",
    "fit_table_height",
    "page_description",
    "project_changes",
    "rest_text",
]
