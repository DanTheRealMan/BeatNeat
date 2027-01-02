"""The Analytics workspace (0.8.6): the Library from many sides, one tab at a time.

Top to bottom: the title, the filter row, the five groups and the selected group's pages
(``application/library_analytics.TABS`` plus Accuracy and Genre explorer), then the figures:
headline numbers as stat tiles, then its charts as cards in as many columns as fit.

Every figure is read off the GUI thread (``TaskRunner``) when its tab is shown, and kept until a
write completes or the filters change. A refresh dims the previous figures, and changing
the selection hides them. The filter row's choices are read on their own after the first tab
(0.8.8: before, they were part of the first tab's read and its time). A failed read shows a
banner with Try again, never a completion message. Every bar, segment, point and tile opens its
drill-down (``drill_requested``: the matching tracks in Library with the current filters,
Activity at a journal's newest row, or a workspace). Export saves
the tab's figures as one CSV file or its visible charts as PNG images, and each card exports its
own chart.

The **Accuracy** page under Quality (``ui/accuracy_report_panel``) shows the
monthly accuracy report of the confident proposals and its history; the filters do not apply
to it.

Sections are tabs that are widgets of their own, built the first time they are opened.
Genre explorer has its own upper tab and its own view controls. A
section takes the filter row (``set_filters``), the "Clicking a chart" setting
(``set_plain_click_selects``), ``shown``, ``mark_stale``, ``refresh`` and ``shutdown`` when it
has them, opens tracks through its ``drill_requested(drill)`` and exports with its own
``export_csv`` / ``export_png``.

Analytics is read-only: nothing here writes a file, a tag or the database (the Accuracy tab's Run
report now stores one report, through the automation server in a read-only window).
"""

from __future__ import annotations

import csv
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from PySide6.QtCore import QEvent, QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QTabBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from beatneat.application.library_analytics import (
    METRICS,
    TABS,
    AnalyticsResult,
    FilterOptions,
    MetricResult,
    SharedReads,
)
from beatneat.domain.analytics import FIRST_YEAR, LAST_YEAR, AnalyticsFilters
from beatneat.messages import display_number, display_time, viewing_draft
from beatneat.ui import messages_settings
from beatneat.ui import review_messages as words
from beatneat.ui.accuracy_report_panel import ACCURACY_TAB
from beatneat.ui.analytics_filter_text import year_range_text
from beatneat.ui.analytics_labels import note as display_note
from beatneat.ui.analytics_labels import tab_labels
from beatneat.ui.analytics_tabs import Page, PageTabs
from beatneat.ui.charts import SELECT_MODIFIER, WIDE_CHARTS_WIDTH, ChartCard, StatRow, csv_rows
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.page_parts import show_part
from beatneat.ui.search_clear import enable_search_clear
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.wrapping_row import WrappingRowLayout

type Drill = dict[str, Any]
type ReadTab = Callable[[str, AnalyticsFilters], AnalyticsResult]
type ReadOptions = Callable[[], FilterOptions]

# A card is at least this wide (scaled by the font) before the grid adds a column.
CARD_MIN_WIDTH: Final = 330
# How long after Analytics first opens its sections are warmed (its first tab's reads go first).
WARM_SECTIONS_MS: Final = 1500
MAX_COLUMNS: Final = 3


@dataclass(frozen=True, slots=True)
class AnalyticsSection:
    """An upper tab built by ``build(parent)`` the first time it is opened."""

    tab: str
    title: str
    description: str
    build: Callable[[QWidget], QWidget]
    # Called once, at idle after Analytics first opens (the tab need not be built): a section
    # starts its readers ahead of its first figure. It must return at once (no work here).
    warm: Callable[[], None] | None = None
    read_scope: Callable[[AnalyticsFilters], AnalyticsResult] | None = None


@dataclass(frozen=True, slots=True)
class _TabRead:
    tab: str
    filters: AnalyticsFilters
    result: AnalyticsResult
    seconds: float
    generation: int


@dataclass(frozen=True, slots=True)
class _OptionsRead:
    # The choices read while ``generation`` was current (a write since makes them stale).
    generation: int
    options: FilterOptions
    whole: bool


class ChartGrid(QWidget):
    """Cards in as many columns as fit the width (one to three).

    The width is the one its tab's scroll area offers (``set_available_width``), not the grid's
    own: three columns' minimum widths hold the grid wider than a narrower page, which then
    scrolled sideways instead of taking fewer columns (0.8.21)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("analyticsChartGrid")
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(12)
        self._grid.setVerticalSpacing(12)
        self._cards: list[QWidget] = []
        self._columns = 0
        self._available = 0
        self._width_timer = deferred_layout_timer(self, self._relayout)

    def set_available_width(self, width: int) -> None:
        if width != self._available:
            self._available = max(0, width)
            self._width_timer.start()

    def add(self, card: QWidget, *, relayout: bool = True) -> None:
        self._cards.append(card)
        if relayout:
            self._relayout(force=True)

    def relayout(self) -> None:
        """Place every card again (after ``add`` without a relayout; 0.8.34)."""

        self._relayout(force=True)

    def cards(self) -> list[QWidget]:
        return list(self._cards)

    def columns(self) -> int:
        return self._columns

    def _wanted_columns(self) -> int:
        scale = max(0.8, self.fontMetrics().height() / 16.0)
        width = max(1, self._available or self.width())
        limit = MAX_COLUMNS if width >= WIDE_CHARTS_WIDTH else 2
        columns = max(1, min(limit, len(self._cards), int(width // (CARD_MIN_WIDTH * scale))))
        # Never more columns than the cards' own minimum widths fit (a larger text needs more).
        widest = max(
            (max(card.minimumWidth(), card.minimumSizeHint().width()) for card in self._cards),
            default=0,
        )
        spacing = self._grid.horizontalSpacing()
        while columns > 1:
            used = min(columns, len(self._cards))
            if used * widest + spacing * (used - 1) <= width:
                break
            columns -= 1
        return columns

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._width_timer.start()

    def _relayout(self, *, force: bool = False) -> None:
        columns = self._wanted_columns()
        if columns == self._columns and not force:
            return
        self._columns = columns
        for card in self._cards:
            self._grid.removeWidget(card)
        for index, card in enumerate(self._cards):
            self._grid.addWidget(card, index // columns, index % columns, Qt.AlignmentFlag.AlignTop)
        for column in range(MAX_COLUMNS):
            self._grid.setColumnStretch(column, 1 if column < columns else 0)


class _TabPage(QScrollArea):
    """One tab's figures: stat rows, then the chart grid."""

    def __init__(self, tab_id: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.tab_id = tab_id
        self.setObjectName("analyticsScroll")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        content.setObjectName("analyticsTabContent")
        self._content = content
        self.setWidget(content)
        self._layout = QVBoxLayout(content)
        self._layout.setContentsMargins(0, 4, 4, 12)
        self._layout.setSpacing(12)
        # Parented at once (it joins the layout only when the tab is built): an unbuilt tab's
        # grid is deleted with the tab, never by Python's collector.
        self.grid = ChartGrid(content)
        self.stat_rows: dict[str, StatRow] = {}
        self.cards: dict[str, ChartCard] = {}
        self._built = False
        # 0.8.35 (part QA): the cards still to build (one or two per event-loop turn), the
        # loading state and the last figures, which a card built later takes.
        self._pending: list[str] = []
        self._loading = False
        self._result: AnalyticsResult | None = None
        self._filters = AnalyticsFilters()
        self._on_drill: Callable[[Drill, str], None] | None = None
        self._save_path: Callable[[str, str], Path | None] | None = None
        # 0.8.61: the "Clicking a chart" setting, for the cards built later too.
        self.plain_click_selects = False
        self._builder = QTimer(self)
        self._builder.setSingleShot(True)
        self._builder.setInterval(0)
        self._builder.timeout.connect(self._build_next)

    def viewportEvent(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Resize:
            # The grid's columns follow the page's width (ChartGrid).
            margins = self._layout.contentsMargins()
            self.grid.set_available_width(
                self.viewport().width() - margins.left() - margins.right()
            )
        return super().viewportEvent(event)

    # 0.8.35 (part QA): cards built per event-loop turn, this long at most (one at least): Qt
    # styles and lays out a new card, about 50 ms on the production copy, in the turn after.
    BUILD_SECONDS = 0.0

    def build(
        self,
        metrics: tuple[str, ...],
        on_drill: Callable[[Drill, str], None],
        save_path: Callable[[str, str], Path | None],
        *,
        progressive: bool = False,
    ) -> None:
        """The tab's stat rows and chart cards; ``progressive`` (the desktop application): the
        cards a turn at a time, one each (0.8.35: the first open of Analytics held the window
        0.3-0.4 s for Qt to style and lay out a tab's cards at once)."""

        if self._built:
            return
        self._built = True
        self._on_drill = on_drill
        self._save_path = save_path
        for metric in metrics:
            spec = METRICS[metric]
            # Leading totals span the page. Totals among the charts keep their
            # place in the grid so the two Health histories stay together.
            if spec.form == "stats" and not self._pending:
                row = StatRow(metric, self._content)
                row.drill_requested.connect(lambda drill, title=spec.title: on_drill(drill, title))
                self.stat_rows[metric] = row
                self._layout.addWidget(row)
            else:
                self._pending.append(metric)
        self._layout.addWidget(self.grid)
        self._layout.addStretch(1)
        if progressive:
            self._builder.start()
        else:
            self.complete()

    @property
    def complete_built(self) -> bool:
        """True once every card of the tab is built."""

        return self._built and not self._pending

    def complete(self) -> None:
        """Build the cards left now."""

        self._builder.stop()
        self._build_some(deadline=None)

    def _build_next(self) -> None:
        self._build_some(time.perf_counter() + self.BUILD_SECONDS)

    def _build_some(self, deadline: float | None) -> None:
        built = False
        while self._pending:
            self._build_card(self._pending.pop(0))
            built = True
            if deadline is not None and time.perf_counter() >= deadline:
                break
        if built:
            # 0.8.34 (part SB): placed once per batch, after its last card (each card placed
            # every card again: a tab of six cards placed 21).
            self.grid.relayout()
        if self._pending:
            self._builder.start()

    def _build_card(self, metric: str) -> None:
        spec = METRICS[metric]
        on_drill, save_path = self._on_drill, self._save_path
        tiles = None
        if spec.form == "stats":
            tiles = StatRow(metric, self.grid, compact=True)
            self.stat_rows[metric] = tiles
        card = ChartCard(metric, spec.title, self.grid, save_path=save_path, tiles=tiles)
        card.set_plain_click_selects(self.plain_click_selects)
        if on_drill is not None:
            card.drill_requested.connect(lambda drill, title=spec.title: on_drill(drill, title))
        self.cards[metric] = card
        self.grid.add(card, relayout=False)
        figures = self._result
        item = (
            None
            if figures is None
            else next((found for found in figures.metrics if found.metric == metric), None)
        )
        if item is not None:
            self._present(item)
        if self._loading:
            card.set_loading(True)

    def set_plain_click_selects(self, selects: bool) -> None:
        self.plain_click_selects = selects
        for card in self.cards.values():
            card.set_plain_click_selects(selects)

    def set_loading(self, loading: bool) -> None:
        self._loading = loading
        for row in self.stat_rows.values():
            row.set_loading(loading)
        for card in self.cards.values():
            card.set_loading(loading)

    def _whole_library(self, item: MetricResult) -> bool:
        # A year played cannot restrict a Library track. Other filters still can.
        return self._filters.active and not (item.filtered and self._filters.for_library().active)

    def set_filters(self, filters: AnalyticsFilters) -> None:
        self._filters = filters
        if self._result is None:
            return
        # A delayed or failed read must not leave figures under another selection.
        current = self._result.filters == filters.for_library()
        show_part(self._content, current)
        if current:
            figures: list[ChartCard | StatRow] = [*self.cards.values(), *self.stat_rows.values()]
            for widget in figures:
                if widget.result is not None:
                    widget.set_scope(self._whole_library(widget.result))

    def show_result(self, result: AnalyticsResult) -> None:
        self._result = result
        for item in result.metrics:
            self._present(item)
        show_part(self._content, True)

    def _present(self, item: MetricResult) -> None:
        if item.metric == "duplicate_kpis" and self._result is not None:
            prints = self._result.by_id().get("fingerprints")
            if prints is not None:
                item = _with_fingerprint_coverage(item, prints)
        widget = self.cards.get(item.metric) or self.stat_rows.get(item.metric)
        if widget is not None:
            widget.set_result(item)
            widget.set_scope(self._whole_library(item))


def _with_fingerprint_coverage(copies: MetricResult, prints: MetricResult) -> MetricResult:
    """The two figures share a filtered Health read. Keep the underlying export intact."""
    counts = {row.key: int(row.values[0] or 0) for row in prints.rows}
    total = sum(counts.values())
    ready = counts.get("ready", 0)
    if ready == total:
        return copies
    note = words.ANALYTICS_COPY_COVERAGE(done=ready, total=total)
    return replace(
        copies,
        rows=tuple(
            replace(
                row,
                values=row.values if ready or any(row.values) else (None,),
                detail=f"{note} {display_note(row.detail)}".strip(),
            )
            for row in copies.rows
        ),
    )


class _ChoiceList(QWidget):
    """A filter menu's body: a search box, checkable choices and Clear."""

    def __init__(self, title: str, search: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        self.search = QLineEdit()
        self.search.setPlaceholderText(search)
        self.search.setAccessibleName(search)
        enable_search_clear(self.search)
        self.search.textChanged.connect(self._filter)
        layout.addWidget(self.search)
        self.list = QListWidget()
        self.list.setObjectName("analyticsFilterList")
        self.list.setAccessibleName(title)
        self.list.setMinimumSize(QSize(320, 260))
        layout.addWidget(self.list)

    def set_choices(
        self, choices: list[tuple[str, str, int]], chosen: set[str], *, numbers: bool = True
    ) -> None:
        """``(value, label, tracks)`` choices; the chosen values start checked."""

        self.list.clear()
        for value, label, tracks in choices:
            item = QListWidgetItem(f"{label}  ({display_number(tracks)})" if numbers else label)
            item.setData(Qt.ItemDataRole.UserRole, value)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if value in chosen else Qt.CheckState.Unchecked
            )
            item.setToolTip(label)
            self.list.addItem(item)
        self._filter(self.search.text())

    def chosen(self) -> list[str]:
        values: list[str] = []
        for row in range(self.list.count()):
            item = self.list.item(row)
            if item.checkState() == Qt.CheckState.Checked:
                values.append(str(item.data(Qt.ItemDataRole.UserRole)))
        return values

    def _filter(self, text: str) -> None:
        needle = text.casefold().strip()
        for row in range(self.list.count()):
            item = self.list.item(row)
            item.setHidden(bool(needle) and needle not in item.text().casefold())


class AnalyticsWorkspace(QWidget):
    """The Analytics workspace: filter row, tabs and figures (see the module)."""

    # (drill, filters): the window opens Library, History or a workspace.
    drill_requested = Signal(object, object)
    audio_origin_requested = Signal()
    place_changed = Signal()
    settings_requested = Signal()

    def __init__(
        self,
        read_tab: ReadTab,
        read_options: ReadOptions,
        *,
        filtered_options: Callable[[AnalyticsFilters, FilterOptions], FilterOptions] | None = None,
        background: Callable[[], bool] = lambda: True,
        save_path: Callable[[str, str], Path | None] | None = None,
        accuracy_panel: QWidget | None = None,
        shared: SharedReads | None = None,
        sections: Sequence[AnalyticsSection] = (),
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("analyticsWorkspace")
        # 0.8.61: what the reads share until the next write (cleared with the figures).
        self.shared = shared
        self.setAccessibleName(words.ANALYTICS_WORKSPACE())
        self._read_tab = read_tab
        self._read_options = read_options
        self._filtered_options = filtered_options
        self._whole_options: FilterOptions | None = None
        self._background = background
        self._save_path = save_path or self._ask_save_path
        self._filters = AnalyticsFilters()
        self._plain_click_selects = False
        self._options: FilterOptions | None = None
        self._options_generation = 0
        self._tab_generation = 0
        self._cache: dict[tuple[str, AnalyticsFilters], _TabRead] = {}
        self._wanted: tuple[str, AnalyticsFilters] | None = None
        # 0.9.11: the filters of the figures each tab shows, until newer ones are read.
        self._drawn: dict[str, AnalyticsFilters] = {}
        self._closed = False
        self.last_read_seconds: dict[str, float] = {}
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._on_read)
        self._runner.failed.connect(self._on_failed)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 14, 20, 12)
        outer.setSpacing(10)
        title_row = QHBoxLayout()
        title_row.setSpacing(16)
        title = QLabel(words.NAV_ANALYTICS())
        title.setObjectName("analyticsTitle")
        title_row.addWidget(title, 0, Qt.AlignmentFlag.AlignBaseline)
        self._long_caption = words.ANALYTICS_CAPTION(modifier=SELECT_MODIFIER)
        self._caption = caption = QLabel(self._long_caption)
        caption.setObjectName("analyticsCaption")
        caption.setWordWrap(True)
        title_row.addWidget(caption, 1, Qt.AlignmentFlag.AlignBaseline)
        outer.addLayout(title_row)

        filters = WrappingRowLayout()
        filters.setSpacing(8)
        self.folders_button = self._menu_button(
            "analyticsFoldersButton", words.ANALYTICS_FOLDERS_ALL()
        )
        self.folders_button.setToolTip(words.ANALYTICS_FOLDER_TIP())
        self.genres_button = self._menu_button(
            "analyticsGenresButton", words.ANALYTICS_GENRES_ALL()
        )
        self.genres_button.setToolTip(words.ANALYTICS_GENRE_TIP())
        self.years_button = self._menu_button("analyticsYearsButton", words.ANALYTICS_YEARS_ALL())
        self.years_button.setToolTip(words.ANALYTICS_YEAR_TIP())
        for button in (self.folders_button, self.genres_button, self.years_button):
            filters.addWidget(button)
        self.track_count = QLabel(self)
        self.track_count.setObjectName("analyticsTrackCount")
        self.track_count.hide()
        filters.addWidget(self.track_count)
        self.clear_filters_button = QPushButton(words.ANALYTICS_CLEAR_FILTERS())
        self.clear_filters_button.setObjectName("analyticsClearFiltersButton")
        self.clear_filters_button.setProperty("kind", "quiet")
        self.clear_filters_button.setToolTip(words.ANALYTICS_CLEAR_FILTERS_TIP())
        self.clear_filters_button.clicked.connect(
            lambda: self.set_filters(AnalyticsFilters(year_by=self._filters.year_by))
        )
        self.clear_filters_button.hide()
        filters.addWidget(self.clear_filters_button)
        filters.addStretch(1)
        self.status_label = QLabel("")
        self.status_label.setObjectName("analyticsStatus")
        filters.addWidget(self.status_label)
        self.audio_origin_button = QPushButton(words.ANALYTICS_ORIGIN())
        self.audio_origin_button.setObjectName("analyticsAudioOriginButton")
        self.audio_origin_button.setAccessibleName(words.ANALYTICS_ORIGIN_ACCESS())
        self.audio_origin_button.setMinimumHeight(24)
        self.audio_origin_button.clicked.connect(self.audio_origin_requested)
        self.audio_origin_button.hide()
        filters.addWidget(self.audio_origin_button)
        self.export_button = QToolButton()
        self.export_button.setObjectName("analyticsExportButton")
        self.export_button.setText(words.ANALYTICS_EXPORT())
        self.export_button.setProperty("menuButton", True)
        self.export_button.setProperty("actionIcon", "export")
        self.export_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.export_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.export_button.setAccessibleName(words.ANALYTICS_EXPORT_TAB())
        self.export_button.setToolTip(words.ANALYTICS_EXPORT_TIP())
        export_menu = QMenu(self.export_button)
        export_menu.addAction(words.ANALYTICS_EXPORT_CSV(), lambda: self.export_tab_csv())
        export_menu.addAction(words.ANALYTICS_EXPORT_PNG(), lambda: self.export_tab_png())
        self.export_button.setMenu(export_menu)
        self.settings_button = QPushButton(messages_settings.CHART_LINK())
        self.settings_button.setObjectName("analyticsSettingsButton")
        self.settings_button.setAccessibleName(self.settings_button.text())
        self.settings_button.setMinimumHeight(24)
        self.settings_button.setProperty("kind", "quiet")
        self.settings_button.clicked.connect(self.settings_requested)
        filters.addWidget(self.settings_button)
        filters.addWidget(self.export_button)
        outer.addLayout(filters)
        self._build_filter_menus()

        self._sections = {section.tab: section for section in sections}
        self._section_widgets: dict[str, QWidget] = {}
        self.accuracy_panel = accuracy_panel
        self.tab_bar = QTabBar(self)
        self.tab_bar.setObjectName("analyticsTabBar")
        self.tab_bar.setAccessibleName(words.ANALYTICS_SECTIONS())
        self.tab_bar.setExpanding(False)
        self.tab_bar.setUsesScrollButtons(False)
        self.tab_bar.setDrawBase(True)
        self._groups: dict[str, list[Page]] = {}
        for item in TABS:
            self._groups.setdefault(item.group, []).append((item.tab, *tab_labels(item)))
        if accuracy_panel is not None:
            self._groups["quality"].append(
                (
                    ACCURACY_TAB,
                    words.ANALYTICS_ACCURACY_TAB(),
                    words.ANALYTICS_ACCURACY_DESCRIPTION(),
                )
            )
        for section in sections:
            self._groups[section.tab] = [(section.tab, section.title, section.description)]
        self._order = ("overview", "collection", "quality", *self._sections, "changes_and_services")
        self._last = dict.fromkeys(self._order, 0)
        self._group = "overview"
        parents = {
            "collection": words.ANALYTICS_TAB_COLLECTION(),
            "quality": words.ANALYTICS_QUALITY(),
            "changes_and_services": words.ANALYTICS_SERVICES(),
        }
        for group in self._order:
            _, title_text, tip = self._groups[group][0]
            index = self.tab_bar.addTab(parents.get(group, title_text).replace("&", "&&"))
            self.tab_bar.setTabData(index, group)
            if group == "overview" or group in self._sections:
                self.tab_bar.setTabToolTip(index, tip)
        outer.addWidget(self.tab_bar)
        self._page_tabs = PageTabs(self)
        self.page_bar = self._page_tabs.first
        outer.addWidget(self._page_tabs)
        self.scope_note = QLabel(words.ANALYTICS_ACCURACY_SCOPE(), self)
        self.scope_note.setObjectName("analyticsScopeNote")
        self.scope_note.setWordWrap(True)
        self.scope_note.hide()
        outer.addWidget(self.scope_note)

        self.error_banner = QFrame()
        self.error_banner.setObjectName("analyticsErrorBanner")
        self.error_banner.setAccessibleName(words.ANALYTICS_ERROR())
        banner_layout = QHBoxLayout(self.error_banner)
        banner_layout.setContentsMargins(14, 10, 14, 10)
        self.error_label = QLabel()
        self.error_label.setObjectName("analyticsErrorText")
        self.error_label.setTextFormat(Qt.TextFormat.PlainText)
        self.error_label.setWordWrap(True)
        banner_layout.addWidget(self.error_label, 1)
        self.retry_button = QPushButton(words.ANALYTICS_RETRY())
        self.retry_button.setObjectName("analyticsRetryButton")
        self.retry_button.clicked.connect(self.refresh)
        banner_layout.addWidget(self.retry_button)
        self.error_banner.hide()
        outer.addWidget(self.error_banner)

        # 0.8.35 (part QA): made in place (each widget placed once: a part built on its own and
        # then placed told every widget in it that its style changed, once per level).
        self.pages = QStackedWidget(self)
        self.pages.setObjectName("analyticsPages")
        self._pages: dict[str, _TabPage] = {}
        for item in TABS:
            page = _TabPage(item.tab, self.pages)
            page.setObjectName(f"analytics_{item.tab}_page")
            self._pages[item.tab] = page
            self.pages.addWidget(page)
        if accuracy_panel is not None:
            accuracy_panel.setParent(self.pages)
            self.pages.addWidget(accuracy_panel)
        outer.addWidget(self.pages, 1)
        self.tab_bar.currentChanged.connect(self._group_changed)
        self._page_tabs.picked.connect(self.show_tab)
        self._shown_once = False

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        text = self._long_caption
        if self.width() < 1000:
            text = words.ANALYTICS_SHORT_CAPTION()
        self._caption.setText(text)

    def reading_status(self) -> str:
        """The activity strip names the page being read, even after a switch."""
        if self._runner.busy:
            for pages in self._groups.values():
                for key, label, _ in pages:
                    if self._runner.phase.startswith(f"analytics:{key}:"):
                        return words.ANALYTICS_READ_PAGE(page=label)
            return words.ANALYTICS_READING()
        for key, panel in self._section_widgets.items():
            if getattr(panel, "reading", False):
                return words.ANALYTICS_READ_PAGE(page=self._sections[key].title)
        if getattr(self.accuracy_panel, "reading", False):
            return words.ANALYTICS_READ_PAGE(page=words.ANALYTICS_ACCURACY_TAB())
        return ""

    # -- sections ------------------------------------------------------------------------------

    def section(self, tab_id: str) -> QWidget | None:
        """The section's widget, once built."""

        return self._section_widgets.get(tab_id)

    def _section_shown(self) -> bool:
        return self.current_tab() in self._sections

    def _ensure_section(self, tab_id: str) -> QWidget:
        widget = self._section_widgets.get(tab_id)
        if widget is not None:
            return widget
        widget = self._sections[tab_id].build(self.pages)
        widget.setParent(self.pages)
        self.pages.addWidget(widget)
        self._section_widgets[tab_id] = widget

        def status(text: str) -> None:
            if self.current_tab() == tab_id:
                self.status_label.setText(text)

        _call(widget, "show_status_in_header", status)
        _call(widget, "set_filters", self._filters.for_library())
        _call(widget, "set_plain_click_selects", self._plain_click_selects)
        signal = getattr(widget, "drill_requested", None)
        if signal is not None:
            signal.connect(
                lambda drill: self.drill_requested.emit(drill, self._filters.for_library())
            )
        return widget

    # -- the filter row ------------------------------------------------------------------------
    def _menu_button(self, name: str, text: str) -> QToolButton:
        button = QToolButton()
        button.setObjectName(name)
        button.setText(text)
        button.setProperty("menuButton", True)
        button.setProperty("actionIcon", "filter")
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        button.setAccessibleName(text)
        return button

    def _build_filter_menus(self) -> None:
        self.folders_choice = _ChoiceList(words.ANALYTICS_FOLDERS(), words.ANALYTICS_FIND_FOLDERS())
        self.genres_choice = _ChoiceList(words.ANALYTICS_GENRES(), words.ANALYTICS_FIND_GENRES())
        for button, choice, apply in (
            (self.folders_button, self.folders_choice, self._apply_folders),
            (self.genres_button, self.genres_choice, self._apply_genres),
        ):
            menu = QMenu(button)
            action = QWidgetAction(menu)
            holder = QWidget()
            holder_layout = QVBoxLayout(holder)
            holder_layout.setContentsMargins(0, 0, 0, 0)
            holder_layout.addWidget(choice)
            buttons = QHBoxLayout()
            buttons.setContentsMargins(8, 0, 8, 8)
            clear = QPushButton(words.ANALYTICS_CLEAR())
            clear.setProperty("kind", "quiet")
            show = QPushButton(words.ANALYTICS_SHOW())
            show.setProperty("kind", "primary")
            buttons.addWidget(clear)
            buttons.addStretch(1)
            buttons.addWidget(show)
            holder_layout.addLayout(buttons)
            action.setDefaultWidget(holder)
            menu.addAction(action)
            menu.aboutToShow.connect(self._fill_choices)
            clear.clicked.connect(
                lambda _checked=False, apply=apply, menu=menu: self._choose(menu, apply, [])
            )
            show.clicked.connect(
                lambda _checked=False, choice=choice, apply=apply, menu=menu: self._choose(
                    menu, apply, choice.chosen()
                )
            )
            button.setMenu(menu)
        years_menu = QMenu(self.years_button)
        years_action = QWidgetAction(years_menu)
        years = QWidget()
        years_layout = QGridLayout(years)
        years_layout.setContentsMargins(10, 10, 10, 10)
        self.year_from = QSpinBox()
        self.year_from.setObjectName("analyticsYearFrom")
        self.year_from.setAccessibleName(words.ANALYTICS_FIRST_YEAR())
        self.year_to = QSpinBox()
        self.year_to.setObjectName("analyticsYearTo")
        self.year_to.setAccessibleName(words.ANALYTICS_LAST_YEAR())
        for box in (self.year_from, self.year_to):
            box.setRange(FIRST_YEAR, LAST_YEAR)
        years_layout.addWidget(QLabel(words.ANALYTICS_FROM()), 0, 0)
        years_layout.addWidget(self.year_from, 0, 1)
        years_layout.addWidget(QLabel(words.ANALYTICS_TO()), 0, 2)
        years_layout.addWidget(self.year_to, 0, 3)
        all_years = QPushButton(words.ANALYTICS_ALL_YEARS())
        all_years.setProperty("kind", "quiet")
        show_years = QPushButton(words.ANALYTICS_SHOW())
        show_years.setProperty("kind", "primary")
        years_layout.addWidget(all_years, 1, 0, 1, 2)
        years_layout.addWidget(show_years, 1, 2, 1, 2)
        years_action.setDefaultWidget(years)
        years_menu.addAction(years_action)
        years_menu.aboutToShow.connect(self._fill_years)
        all_years.clicked.connect(lambda: self._choose_years(years_menu, None, None))
        show_years.clicked.connect(
            lambda: self._choose_years(years_menu, self.year_from.value(), self.year_to.value())
        )
        self.years_button.setMenu(years_menu)

    def _choose(self, menu: QMenu, apply: Callable[[list[str]], None], values: list[str]) -> None:
        menu.close()
        apply(values)

    def _choose_years(self, menu: QMenu, first: int | None, last: int | None) -> None:
        menu.close()
        self._apply_years(first, last)

    def _fill_choices(self, *, preserve: bool = False, request: bool = True) -> None:
        options = self._options or self._whole_options
        if self._options is None and request:
            self._start_options_read(requested=True)
        if options is None:
            return
        numbers = self._options is not None
        folders = set(self.folders_choice.chosen()) if preserve else set(self._filters.folders)
        genres = set(self.genres_choice.chosen()) if preserve else set(self._filters.genres)
        self.folders_choice.set_choices(
            [(path, path, count) for path, count in options.folders], folders, numbers=numbers
        )
        self.genres_choice.set_choices(
            [(genre, genre, count) for genre, count in options.genres]
            + [("", words.LIBRARY_NO_GENRE(), options.no_genre)],
            genres,
            numbers=numbers,
        )

    def _fill_years(self) -> None:
        options = self._whole_options
        if options is None:
            self._start_options_read(requested=True)
            return
        first, last = options.year_range or (1950, 2026)
        self.year_from.setValue(self._filters.year_from or first)
        self.year_to.setValue(self._filters.year_to or last)

    def _apply_folders(self, folders: list[str]) -> None:
        self.set_filters(replace(self._filters, folders=tuple(folders)))

    def _apply_genres(self, genres: list[str]) -> None:
        self.set_filters(replace(self._filters, genres=tuple(genres)))

    def _apply_years(self, first: int | None, last: int | None) -> None:
        if first is not None and last is not None and first > last:
            first, last = last, first
        self.set_filters(replace(self._filters, year_from=first, year_to=last))

    @property
    def filters(self) -> AnalyticsFilters:
        return self._filters

    def set_plain_click_selects(self, selects: bool) -> None:
        """0.8.61, the "Clicking a chart" setting: a plain click on a mark selects it (True;
        Enter, a double-click or the menu opens the selection) or opens its tracks (False,
        the default). Ctrl+click (Cmd+click on a Mac) adds a mark either way."""

        self._plain_click_selects = selects
        for page in self._pages.values():
            page.set_plain_click_selects(selects)
        for widget in self._section_widgets.values():
            _call(widget, "set_plain_click_selects", selects)

    @property
    def plain_click_selects(self) -> bool:
        return self._plain_click_selects

    def set_filters(self, filters: AnalyticsFilters) -> None:
        """Scope every figure to ``filters`` and read the current tab again."""

        library = filters.for_library()
        changed = library != self._filters.for_library()
        if changed:
            self._invalidate_tabs()
        self._filters = filters
        if changed:
            self._options_generation += 1
            self._options = None if library.active else self._whole_options
            if self._whole_options is not None:
                self._fill_choices(request=False)
        folders = len(filters.folders)
        self.folders_button.setText(
            words.ANALYTICS_FOLDERS_ALL()
            if not folders
            else words.ANALYTICS_FOLDERS_SELECTED(n=folders)
        )
        genres = filters.genres
        self.genres_button.setText(
            words.ANALYTICS_GENRES_ALL()
            if not genres
            else words.ANALYTICS_GENRES_SINGLE(genre=genres[0] or words.LIBRARY_NO_GENRE())
            if len(genres) == 1
            else words.ANALYTICS_GENRES_SELECTED(n=len(genres))
        )
        years = year_range_text(filters)
        self.years_button.setText(
            words.ANALYTICS_YEARS_SELECTED(years=years) if years else words.ANALYTICS_YEARS_ALL()
        )
        for button in (self.folders_button, self.genres_button, self.years_button):
            button.setAccessibleName(button.text())
        show_part(self.clear_filters_button, filters.active)
        self._update_scope_note()
        for widget in self._section_widgets.values():
            _call(widget, "set_filters", library)
        if not changed:
            return
        if self._section_shown():
            self._load_section_count()
        elif not self._accuracy_shown():
            self.refresh()
        self._start_read()

    def _update_scope_note(self) -> None:
        accuracy = self._accuracy_shown()
        for control in (
            self.folders_button,
            self.genres_button,
            self.years_button,
            self.clear_filters_button,
        ):
            control.setEnabled(not accuracy)
        show_part(self.scope_note, accuracy)
        page = self._pages.get(self.current_tab())
        if page is not None:
            page.set_filters(self._filters)
        self._show_count()

    def _show_count(self) -> None:
        filters = self._filters.for_library()
        read = self._cache.get((self.current_tab(), filters))
        if self._section_shown() and read is None:
            # Genre explorer shares the same track selection as the chart pages.
            read = next(iter(self._cache.values()), None)
        count = read.result.filtered_tracks if read is not None else None
        self.track_count.setText(
            words.ANALYTICS_FILTERED_TRACKS(n=count) if count is not None else ""
        )
        show_part(self.track_count, count is not None and not self._accuracy_shown())

    def _accuracy_shown(self) -> bool:
        return self.accuracy_panel is not None and self.current_tab() == ACCURACY_TAB

    # -- tabs and reads -----------------------------------------------------------------------
    def current_tab(self) -> str:
        return self._groups[self._group][self._last[self._group]][0]

    def current_title(self) -> str:
        return self._groups[self._group][self._last[self._group]][1]

    def _group_changed(self, index: int) -> None:
        group = self._order[index]
        self.show_tab(self._groups[group][self._last[group]][0])

    def show_tab(self, tab_id: str) -> None:
        if self.current_tab() == tab_id:
            return
        for group, pages in self._groups.items():
            for index, (key, _, _) in enumerate(pages):
                if tab_id != key:
                    continue
                # Commit both rows before notifying either readers or navigation history.
                self._group = group
                self._last[group] = index
                upper = self._order.index(group)
                with QSignalBlocker(self.tab_bar):
                    self.tab_bar.setCurrentIndex(upper)
                nested = group != "overview" and group not in self._sections
                self._page_tabs.select(
                    words.ANALYTICS_PAGES(group=self.tab_bar.tabText(upper)),
                    pages if nested else (),
                    index,
                )
                self._tab_changed()
                self.place_changed.emit()
                return
        raise ValueError(f"Unknown Analytics tab: {tab_id}")

    def page(self, tab_id: str) -> _TabPage:
        return self._pages[tab_id]

    def _tab_changed(self) -> None:
        tab_id = self.current_tab()
        self._wanted = None
        show_part(self.audio_origin_button, tab_id == "health")
        self.status_label.clear()
        self.error_banner.hide()
        widget: QWidget
        if tab_id in self._sections:
            widget = self._ensure_section(tab_id)
            export = callable(getattr(widget, "export_csv", None))
        elif tab_id == ACCURACY_TAB and self.accuracy_panel is not None:
            widget = self.accuracy_panel
            export = False
        else:
            widget = self._pages[tab_id]
            export = True
        show_part(self.export_button, export)
        self.pages.setCurrentWidget(widget)
        self._update_scope_note()
        self.load_current()

    def complete(self) -> None:
        """Build every card of the tabs built so far now (the tour, tests: ``build_all``)."""

        for page in self._pages.values():
            if page.complete_built is False and page._built:
                page.complete()

    def workspace_shown(self) -> None:
        """The window opened Analytics: read the current tab (from the cache when fresh)."""

        first = not self._shown_once
        self._shown_once = True
        self.load_current()
        if first:
            QTimer.singleShot(WARM_SECTIONS_MS, self._warm_sections)

    def _warm_sections(self) -> None:
        if self._closed:
            return
        for section in self._sections.values():
            if section.warm is not None:
                section.warm()

    def _invalidate_tabs(self) -> None:
        # A read started before a write or an intervening filter change can still finish
        # after the user has returned to the very same range.
        self._tab_generation += 1
        self._cache.clear()
        self.track_count.hide()
        self._wanted = None

    def mark_stale(self) -> None:
        """A write completed: every cached figure (and the filter choices) is out of date; read
        again when shown."""

        self._invalidate_tabs()
        if self.shared is not None:
            self.shared.clear()
        self._options = None
        self._whole_options = None
        self.folders_choice.list.clear()
        self.genres_choice.list.clear()
        self._options_generation += 1
        for widget in self._section_widgets.values():
            _call(widget, "mark_stale")
        if self.accuracy_panel is not None:
            mark_stale = getattr(self.accuracy_panel, "mark_stale", None)
            if callable(mark_stale):
                mark_stale()
        if self.isVisible() and self._shown_once:
            self.load_current()

    def refresh(self) -> None:
        """Read the current tab again (Try again, and after a filter change)."""

        if self._section_shown():
            _call(self._ensure_section(self.current_tab()), "refresh")
            self._load_section_count()
            return
        if self._accuracy_shown():
            refresh = getattr(self.accuracy_panel, "refresh", None)
            if callable(refresh):
                refresh()
            return
        self._cache.pop((self.current_tab(), self._filters.for_library()), None)
        self.load_current()

    def _load_section_count(self) -> None:
        tab_id = self.current_tab()
        filters = self._filters.for_library()
        if (
            filters.active
            and not self._cache
            and self._sections[tab_id].read_scope is not None
            and self._runner.phase != f"analytics:{tab_id}:{self._tab_generation}"
        ):
            self._wanted = (tab_id, filters)
            self._start_read()

    def load_current(self) -> None:
        if self._closed:
            return
        tab_id = self.current_tab()
        if tab_id in self._sections:
            _call(self._ensure_section(tab_id), "shown")
            self._load_section_count()
            return
        if self._accuracy_shown():
            shown = getattr(self.accuracy_panel, "shown", None)
            if callable(shown):
                shown()
            return
        page = self._pages[tab_id]
        spec = next(item for item in TABS if item.tab == tab_id)
        page.build(spec.metrics, self._drill, self._save_path, progressive=self._background())
        filters = self._filters.for_library()
        cached = self._cache.get((tab_id, filters))
        if cached is not None:
            self._render(cached)
            return
        page.set_loading(True)
        self.status_label.setText(words.ANALYTICS_READING())
        if not self._background():
            try:
                read = self._read(tab_id, filters, self._tab_generation)
            except Exception as exc:  # shown as a banner, never a completion message
                self._show_error(str(exc) or type(exc).__name__)
                return
            self._accept(read)
            return
        if self._runner.phase == f"analytics:{tab_id}:{self._tab_generation}":
            return
        self._wanted = (tab_id, filters)
        self._start_read()

    def _start_read(self) -> None:
        if self._closed or self._runner.busy:
            return
        if self._wanted is None:
            self._start_options_read()
            return
        tab_id, filters = self._wanted
        self._wanted = None
        generation = self._tab_generation
        self._runner.start(
            f"analytics:{tab_id}:{generation}",
            lambda _progress: self._read(tab_id, filters, generation),
        )

    def _start_options_read(self, *, requested: bool = False) -> None:
        # The filter row's choices, after the tab (a tab read always goes first).
        if (
            self._closed
            or self._runner.busy
            or self._options is not None
            or not (requested or self._shown_once)
        ):
            return
        generation = self._options_generation
        whole, filters, read = (
            self._whole_options,
            self._filters.for_library(),
            self._filtered_options,
        )
        if whole is not None and read is None:
            return

        def work(_progress: object) -> _OptionsRead:
            if whole is None or read is None:
                return _OptionsRead(generation, self._read_options(), True)
            return _OptionsRead(generation, read(filters, whole), False)

        self._runner.start(
            "analytics:options",
            work,
        )

    def _read(self, tab_id: str, filters: AnalyticsFilters, generation: int) -> _TabRead:
        started = time.perf_counter()
        section = self._sections.get(tab_id)
        if section is not None and section.read_scope is not None:
            result = section.read_scope(filters)
        else:
            result = self._read_tab(tab_id, filters)
        return _TabRead(tab_id, filters, result, time.perf_counter() - started, generation)

    def _on_read(self, _phase: str, result: object) -> None:
        if self._closed:
            return
        if isinstance(result, _TabRead):
            self._accept(result)
        elif (
            isinstance(result, _OptionsRead)
            and result.generation == self._options_generation
            and self._options is None
        ):
            if result.whole:
                self._whole_options = result.options
                self._fill_years()
            if not result.whole or not self._filters.for_library().active:
                self._options = result.options
            self._fill_choices(preserve=not result.whole, request=False)
        self._start_read()

    def _on_failed(self, phase: str, message: str) -> None:
        if self._closed:
            return
        if phase == "analytics:options":
            # A failed read leaves names only. The menu can request a retry.
            if self._wanted is not None:
                self._start_read()
            return
        if phase == f"analytics:{self.current_tab()}:{self._tab_generation}":
            self._show_error(message)
        self._start_read()

    def _accept(self, read: _TabRead) -> None:
        if read.generation != self._tab_generation or read.filters != self._filters.for_library():
            return
        self.last_read_seconds[read.tab] = read.seconds
        self._cache[(read.tab, read.filters)] = read
        if self._section_shown():
            self.error_banner.hide()
            self._show_count()
        elif read.tab == self.current_tab():
            self._render(read)

    def _render(self, read: _TabRead) -> None:
        self.error_banner.hide()
        page = self._pages[read.tab]
        page.show_result(read.result)
        self._show_count()
        self._drawn[read.tab] = read.filters
        page.set_loading(False)
        when = (
            display_time(datetime.now(UTC))
            if viewing_draft()
            else time.strftime("%H:%M", time.localtime())
        )
        self.status_label.setText(
            words.ANALYTICS_READ(when=when, elapsed=display_number(read.seconds, decimals=1))
        )

    def _show_error(self, message: str) -> None:
        page = self._pages.get(self.current_tab())
        if page is not None:
            page.set_loading(False)
        self.status_label.setText("")
        self.error_label.setText(words.ANALYTICS_FAILED(error=message[:300]))
        self.error_banner.show()

    def _drill(self, drill: Drill, chart: str) -> None:
        # 0.9.11: the filters its number was counted with. While newer figures are read (or
        # after that read failed), the ones on screen are still the earlier filters'.
        shown = self._drawn.get(self.current_tab(), self._filters.for_library())
        self.drill_requested.emit({**drill, "chart": chart}, shown)

    # -- export ----------------------------------------------------------------------------
    def _ask_save_path(self, suggested: str, file_filter: str) -> Path | None:
        name, _selected = QFileDialog.getSaveFileName(
            self, words.ANALYTICS_EXPORT(), suggested, file_filter
        )
        return Path(name) if name else None

    def current_results(self) -> list[MetricResult]:
        cached = self._cache.get((self.current_tab(), self._filters.for_library()))
        return [] if cached is None else list(cached.result.metrics)

    def export_tab_csv(self, path: Path | None = None) -> Path | None:
        """Save every figure of the current tab in one CSV file, one block per figure."""

        section = self._section_widgets.get(self.current_tab())
        if section is not None:
            export = getattr(section, "export_csv", None)
            return export(path) if callable(export) else None
        results = self.current_results()
        if not results:
            return None
        target = path or self._save_path(
            f"analytics-{self.current_tab()}.csv", words.ANALYTICS_FILTER_CSV()
        )
        if target is None:
            return None
        with target.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            for index, result in enumerate(results):
                if index:
                    writer.writerow([])
                writer.writerow([result.title])
                writer.writerows(csv_rows(result))
        return target

    def export_tab_png(self, path: Path | None = None) -> Path | None:
        """Save the current tab's figures as they look now (the whole tab, one PNG)."""

        section = self._section_widgets.get(self.current_tab())
        if section is not None:
            export = getattr(section, "export_png", None)
            return export(path) if callable(export) else None
        page = self._pages.get(self.current_tab())
        if page is None:
            return None
        target = path or self._save_path(
            f"analytics-{self.current_tab()}.png", words.ANALYTICS_FILTER_PNG()
        )
        if target is None:
            return None
        content = page.widget()
        if content is None or not content.grab().save(str(target), "PNG"):
            raise OSError(words.ANALYTICS_PNG_ERROR(path=str(target)))
        return target

    # -- the window closes -------------------------------------------------------------------
    def shutdown(self) -> None:
        """The window is closing: ignore a read still running and start none."""

        self._closed = True
        self._wanted = None
        self._runner.discard()
        for widget in self._section_widgets.values():
            _call(widget, "shutdown")
        shutdown = getattr(self.accuracy_panel, "shutdown", None)
        if callable(shutdown):
            shutdown()

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def reading(self) -> bool:
        return self._runner.busy


def _call(widget: QWidget, name: str, *args: object) -> None:
    """Call a section's hook when it has one (sections are duck-typed)."""

    hook = getattr(widget, name, None)
    if callable(hook):
        hook(*args)


__all__ = [
    "CARD_MIN_WIDTH",
    "AnalyticsSection",
    "AnalyticsWorkspace",
    "ChartGrid",
]
