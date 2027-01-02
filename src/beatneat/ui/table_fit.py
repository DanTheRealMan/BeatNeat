"""One table-fitting helper: the columns shrink to fit the window (0.8.15).

At 1366 or 1024 px, or at Large text, a table's columns used to overflow into a horizontal scroll
bar. ``TableFitter`` lays a table's visible columns out in the width its viewport has:

* **Elastic** columns (``TableFit.elastic``: Library's Title, Artist, Album and Folder) share the
  width left over, in proportion to their default widths, each at least its minimum (given in
  characters of the table's font, so it grows with the Text size). Their text is elided and the
  full value shows on hover.
* **Compact** columns (``TableFit.compact``: Year, Length, Format, State) keep their content width:
  the widest of a content sample (or a width function of the font, for a state badge) and the
  column title.
* Every other column keeps its width (the remembered one, or its default).
* A column the user resized (dragging its edge, or a double-click on it) keeps the user's width;
  ``PersistentTableBehavior`` remembers it as before, and **Fit columns to the window** (the
  header's menu) gives the column back to the fit.
* When no elastic column is left to take the rest, the last visible column takes it (never
  remembered as the user's), so the table always fills its pane.
* A horizontal scroll bar appears only when the minimums do not fit.
* 0.8.37 (part RD2, V-04): **columns that give way** (``TableFit.give_way``, in order): when the
  table is too narrow to give every elastic column ``comfort`` characters, the first of them is
  hidden, then the next, until the rest are comfortable; they come back, in reverse order, when the
  room does (Review's queue at 1366 px hides Duration integrity, Provider and Album rather than
  cut every column to a few letters). A column the user resized, or one hidden by anything but
  the fitter, never takes part.

The fit runs when the viewport is resized or shown, a column is shown or hidden, the font or style
changes (Text size) and after a user's resize ends; its own resizes are never taken for the
user's. ``fit_widths`` is the pure arithmetic, tested on its own.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Final, Literal, cast

from PySide6.QtCore import QAbstractItemModel, QEvent, QObject, QPoint, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QAction, QFont, QFontMetrics, QHelpEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QHeaderView, QMenu, QTableView, QToolTip, QWidget

from beatneat.ui import review_messages as words

ContentWidth = str | Callable[[QFont], int]
ColumnRole = Literal["elastic", "compact", "fixed"]
# The text margins and focus frame of a cell, and the sort indicator beside a column title.
CELL_PADDING: Final = 18
TITLE_PADDING: Final = 34
MIN_COLUMN_WIDTH: Final = 56
FIT_ACTION_TEXT: Final = words.LIBRARY_FIT_COLUMNS.text


@dataclass(frozen=True, slots=True)
class TableFit:
    """Which logical columns stretch (with their minimum in characters) and which keep their
    content width (a sample of the widest content, or a width function of the font)."""

    # 0.9.9: a minimum can be a width function of the font too (words that must stay whole).
    elastic: Mapping[int, float | Callable[[QFont], int]]
    compact: Mapping[int, ContentWidth] = field(default_factory=dict)
    # Each elastic column's share of the room. Without any, a column's share is its default
    # width; with some, a column that is not named has a share of 1 (0.9.9: never its width in
    # pixels, which left the named columns their minimum).
    weights: Mapping[int, float] = field(default_factory=dict)
    # 0.8.37 (V-04): the columns hidden, in this order, while the elastic columns cannot have
    # ``comfort`` characters each; shown again when they can.
    give_way: tuple[int, ...] = ()
    comfort: float = 0.0
    # 0.9.10: a compact column's width once every give-way column is hidden, or the elastic ones
    # shown can't have ``short_below`` characters each: the names need the room more.
    short: Mapping[int, ContentWidth] = field(default_factory=dict)
    short_below: float = 0.0

    def __post_init__(self) -> None:
        overlap = set(self.elastic) & set(self.compact)
        if overlap:
            raise ValueError(f"Columns {sorted(overlap)} cannot be elastic and compact.")
        if any(not callable(minimum) and minimum <= 0 for minimum in self.elastic.values()):
            raise ValueError("An elastic column's minimum must be positive.")


@dataclass(frozen=True, slots=True)
class FitColumn:
    """One visible column as the arithmetic sees it."""

    logical: int
    role: ColumnRole
    width: int
    minimum: int = MIN_COLUMN_WIDTH
    weight: float = 1.0
    # 0.9.9: the width in which the column's title stays whole, wherever there is room for it.
    title: int = 0


def fit_widths(available: int, columns: Sequence[FitColumn]) -> dict[int, int]:
    """Widths for ``columns`` (in visual order) that fill ``available`` pixels.

    Fixed and compact columns keep their widths; elastic ones share the rest by weight, none
    below its minimum (then the total exceeds ``available`` and the table scrolls). Without an
    elastic column the last column takes what is left over.
    """

    widths = {column.logical: max(1, column.width) for column in columns}
    if not columns:
        return widths
    elastic = [column for column in columns if column.role == "elastic"]
    taken = sum(widths[column.logical] for column in columns if column.role != "elastic")
    room = available - taken
    if not elastic:
        if room > 0:
            last = columns[-1].logical
            widths[last] += room
        return widths
    minimums = {column.logical: max(1, column.minimum) for column in elastic}
    if room <= sum(minimums.values()):
        widths.update(minimums)
        return widths
    # The titles that fit: the ones that need the least more room first.
    spare = room - sum(minimums.values())
    for column in sorted(elastic, key=lambda column: column.title - minimums[column.logical]):
        more = column.title - minimums[column.logical]
        if 0 < more <= spare:
            minimums[column.logical] += more
            spare -= more
    # Water-filling: a column whose share falls below its minimum gets its minimum, and the
    # others share what remains, until every share holds.
    free = list(elastic)
    budget = float(room)
    settled: dict[int, int] = {}
    while True:
        total_weight = sum(max(column.weight, 1e-6) for column in free)
        below = [
            column
            for column in free
            if budget * max(column.weight, 1e-6) / total_weight < minimums[column.logical]
        ]
        if not below:
            break
        for column in below:
            settled[column.logical] = minimums[column.logical]
            budget -= minimums[column.logical]
            free.remove(column)
    total_weight = sum(max(column.weight, 1e-6) for column in free)
    for column in free:
        settled[column.logical] = int(budget * max(column.weight, 1e-6) / total_weight)
    # The pixels lost to rounding go to the last elastic column.
    last_elastic = elastic[-1].logical
    settled[last_elastic] += room - sum(settled.values())
    widths.update(settled)
    return widths


class TableFitter(QObject):
    """Keeps one table's columns fitted to its viewport (see the module docstring)."""

    # A column the user resized (logical column, width); and the user's widths given back.
    user_resized = Signal(int, int)
    user_widths_cleared = Signal()

    def __init__(
        self,
        table: QTableView,
        fit: TableFit,
        *,
        default_widths: Sequence[int] = (),
        user_widths: Mapping[int, int] | None = None,
    ) -> None:
        header = table.horizontalHeader()
        super().__init__(header)
        self.setObjectName("tableFitter")
        self._table = table
        self._header = header
        # Kept so the event filter never calls into a header being deleted.
        self._header_viewport = header.viewport()
        self._fit = fit
        shares = fit.weights or dict(enumerate(default_widths))
        self._weights = {column: float(shares.get(column, 1.0)) for column in fit.elastic}
        self._user: dict[int, int] = dict(user_widths or {})
        # 0.8.37 (V-04): the give-way columns this fitter hid (it shows only those again).
        self._given_way: set[int] = set()
        # 0.9.10: the columns asked for in the Columns menu never give way.
        self._asked_for: set[int] = set()
        self._short = False  # the fit's ``short`` widths count
        self._applying = False
        self._pointer_down = False
        header.setStretchLastSection(False)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self.apply)
        header.sectionResized.connect(self._section_resized)
        header.sectionCountChanged.connect(self._section_count_changed)
        table.installEventFilter(self)
        table.viewport().installEventFilter(self)
        self._header_viewport.installEventFilter(self)
        if not getattr(table, "shows_full_text", False):
            _watch(table.viewport(), _FullTextTooltips, table)
        explain_cut_titles(header)
        self.schedule()

    def release(self) -> None:
        """Disconnect the fitter before the table gets a new column schema."""
        self._timer.stop()
        self._header.sectionResized.disconnect(self._section_resized)
        self._header.sectionCountChanged.disconnect(self._section_count_changed)
        self._table.removeEventFilter(self)
        self._table.viewport().removeEventFilter(self)
        self._header_viewport.removeEventFilter(self)
        self.setObjectName("")
        self.deleteLater()

    # State ------------------------------------------------------------------------------------

    @property
    def applying(self) -> bool:
        """True while the fitter itself resizes columns (never the user's widths)."""

        return self._applying

    @property
    def fit(self) -> TableFit:
        return self._fit

    def user_widths(self) -> dict[int, int]:
        return dict(self._user)

    @property
    def changed_by_hand(self) -> bool:
        return bool(self._user or self._asked_for)

    @contextmanager
    def setting_widths(self) -> Iterator[None]:
        """Widths set by code inside this block are defaults, not the user's (a table that
        refills its columns)."""

        applying, self._applying = self._applying, True
        try:
            yield
        finally:
            self._applying = applying
        self.schedule()

    def set_user_width(self, column: int, width: int) -> None:
        """Keep ``column`` at ``width`` (a user's resize), then fit the rest around it."""

        self._user[column] = max(MIN_COLUMN_WIDTH, int(width))
        self.schedule()

    def reset(self) -> None:
        """Fit columns to the window: every user width goes back to the fit."""

        self._user.clear()
        self._asked_for.clear()
        self.user_widths_cleared.emit()
        self.apply()

    def show_column(self, column: int, shown: bool) -> None:
        """What the Columns menu asked for stays, also when the table is too narrow for it."""

        self._given_way.discard(column)
        if shown:
            # Adding one column is not permission to hide a different one. Keep the
            # current set until Fit columns resets it. The table scrolls at its minima.
            self._asked_for.update(
                index
                for index in self._fit.give_way
                if index < self._header.count() and not self._header.isSectionHidden(index)
            )
            self._asked_for.add(column)
        else:
            self._asked_for.discard(column)
        self._header.setSectionHidden(column, not shown)

    # Fitting ----------------------------------------------------------------------------------

    @Slot(int, int)
    def _section_count_changed(self, _old: int, _new: int) -> None:
        self.schedule()

    def schedule(self) -> None:
        self._timer.start()

    @property
    def given_way(self) -> frozenset[int]:
        """The columns hidden because the table is too narrow for them (0.8.37, V-04)."""

        return frozenset(self._given_way)

    def plan(
        self, *, shown: frozenset[int] = frozenset(), hidden: frozenset[int] = frozenset()
    ) -> list[FitColumn]:
        """The visible columns in visual order, with their roles, widths and minimums (0.8.37:
        as if ``shown`` were visible and ``hidden`` were not)."""

        header = self._header
        model = cast(QAbstractItemModel | None, self._table.model())
        if model is None:
            return []
        metrics = QFontMetrics(self._table.font())
        title_metrics = QFontMetrics(header.font())
        character = max(1, metrics.averageCharWidth())
        checkbox_section = getattr(header, "checkbox_section", None)
        gutter_of = getattr(header, "checkbox_gutter", None)
        gutter = int(gutter_of()) if callable(gutter_of) else 0
        columns: list[FitColumn] = []
        for visual in range(header.count()):
            logical = header.logicalIndex(visual)
            if logical < 0 or logical in hidden:
                continue
            if header.isSectionHidden(logical) and logical not in shown:
                continue
            title = model.headerData(logical, Qt.Orientation.Horizontal)
            title_width = title_metrics.horizontalAdvance(str(title or "")) + TITLE_PADDING
            extra = gutter if logical == checkbox_section else 0
            current = header.sectionSize(logical)
            if logical in self._user:
                columns.append(FitColumn(logical, "fixed", self._user[logical]))
            elif logical in self._fit.compact:
                sample = self._fit.compact[logical]
                if self._short:
                    sample = self._fit.short.get(logical, sample)
                content = (
                    sample(self._table.font())
                    if callable(sample)
                    else metrics.horizontalAdvance(sample) + CELL_PADDING
                )
                width = max(MIN_COLUMN_WIDTH, content, title_width) + extra
                columns.append(FitColumn(logical, "compact", width))
            elif logical in self._fit.elastic:
                # The title is whole while there is room; at the minimum it may elide (its tooltip
                # and sort still work).
                least = self._fit.elastic[logical]
                minimum = max(
                    MIN_COLUMN_WIDTH,
                    least(self._table.font())
                    if callable(least)
                    else int(least * character) + CELL_PADDING,
                )
                columns.append(
                    FitColumn(
                        logical,
                        "elastic",
                        current,
                        minimum=minimum + extra,
                        weight=self._weights.get(logical, 1.0),
                        title=title_width + extra,
                    )
                )
            else:
                columns.append(FitColumn(logical, "fixed", current))
        return columns

    def apply(self, *, available: int | None = None) -> None:
        """Fit now, optionally to a viewport width the caller is about to reveal."""

        table = self._table
        if self._pointer_down and not (QApplication.mouseButtons() & Qt.MouseButton.LeftButton):
            self._pointer_down = False  # the release went elsewhere (a menu took it)
        if not table.isVisible() or self._pointer_down:
            return
        if available is None:
            available = table.viewport().width()
        if available <= 0:
            return
        self._give_way(available)
        columns = self.plan()
        widths = fit_widths(available, columns)
        self._applying = True
        try:
            for column in columns:
                width = widths[column.logical]
                if self._header.sectionSize(column.logical) != width:
                    self._header.resizeSection(column.logical, width)
        finally:
            self._applying = False

    def _give_way(self, available: int) -> None:
        """Hide the give-way columns, in order, until the elastic columns left are comfortable;
        show those this fitter hid when they fit again (0.8.37, V-04)."""

        header = self._header
        order = [
            column
            for column in self._fit.give_way
            if column not in self._user
            and column not in self._asked_for
            and column < header.count()
            and (column in self._given_way or not header.isSectionHidden(column))
        ]
        self._short = False
        if not order or self._fit.comfort <= 0:
            return
        character = max(1, QFontMetrics(self._table.font()).averageCharWidth())
        comfortable = int(self._fit.comfort * character) + CELL_PADDING
        # Measure with the compact alternative before giving up a whole column.
        self._short = bool(self._fit.short)
        candidates = frozenset(self._given_way)
        widths = {
            column.logical: (
                max(column.minimum, comfortable) if column.role == "elastic" else column.width
            )
            for column in self.plan(shown=candidates)
        }
        # Hiding a column removes its width requirement. Measure the header once per fit.
        need = sum(widths.values())
        hide: set[int] = set()
        for column in order:
            if need <= available:
                break
            hide.add(column)
            need -= widths.pop(column, 0)
        applying, self._applying = self._applying, True
        try:
            for column in order:
                wanted = column in hide
                if header.isSectionHidden(column) != wanted:
                    self._table.setColumnHidden(column, wanted)
        finally:
            self._applying = applying
        self._given_way = hide
        if self._fit.short:
            self._short = False
            least = int(self._fit.short_below * character) + CELL_PADDING
            wish = sum(
                least if column.role == "elastic" else column.width for column in self.plan()
            )
            self._short = len(hide) == len(order) or wish > available

    def _section_resized(self, logical: int, old_size: int, new_size: int) -> None:
        if self._applying:
            return
        if old_size <= 0 or new_size <= 0:
            self.schedule()  # a column was shown or hidden: fit again
            return
        # Anything else that resized a column is the user's (a drag, a double-click on its
        # edge, or a remembered width set by code): it keeps that width.
        self._user[logical] = new_size
        self.user_resized.emit(logical, new_size)
        if not self._pointer_down:
            self.schedule()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        kind = event.type()
        if watched is self._header_viewport:
            if (
                kind in {QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick}
                and isinstance(event, QMouseEvent)
                and event.button() == Qt.MouseButton.LeftButton
            ):
                self._pointer_down = True  # a drag of a column's edge may follow
            elif kind == QEvent.Type.MouseButtonRelease:
                self._pointer_down = False
                self.schedule()
            return False
        if kind in {
            QEvent.Type.Resize,
            QEvent.Type.Show,
            QEvent.Type.FontChange,
            QEvent.Type.StyleChange,
            QEvent.Type.Polish,
        }:
            self.schedule()
        return False


class _TableTooltips(QObject):
    """An event filter of one table, or of its header, that holds the table.

    0.9.9: a table that nobody holds any more waits for Python's garbage collection, and Qt still
    delivers its events. A filter is Python code, so the collection can start in the middle of
    such an event. One filter for all tables let it delete the table there, which ended the
    program. Python holds a filter while it runs, and so this one's table as well."""

    def __init__(self, viewport: QWidget, table: QWidget | None) -> None:
        super().__init__(viewport)
        self._table = table


def _watch(viewport: QWidget, kind: type[_TableTooltips], table: QWidget | None) -> None:
    """Install a filter of this kind once."""

    direct = Qt.FindChildOption.FindDirectChildrenOnly
    if viewport.findChild(kind, options=direct) is None:
        viewport.installEventFilter(kind(viewport, table))


class _FullTextTooltips(_TableTooltips):
    """Shows a cell's complete value on hover (its own tooltip first), for tables that do not
    show it themselves (``SelectionCheckBoxTableView`` does)."""

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() != QEvent.Type.ToolTip or not isinstance(event, QHelpEvent):
            return False
        table = watched.parent()
        if not isinstance(table, QTableView):
            return False
        index = table.indexAt(event.pos())
        if not index.isValid():
            return False
        tooltip = index.data(Qt.ItemDataRole.ToolTipRole)
        value = tooltip if isinstance(tooltip, str) and tooltip else index.data()
        text = "" if value is None else str(value)
        if not text:
            return False
        QToolTip.showText(event.globalPos(), text, table.viewport(), table.visualRect(index))
        return True


class _ElidedTitleTooltips(_TableTooltips):
    """Shows a column's whole title on hover when its section is too narrow for it (the column's
    own tooltip, or the header's, follows it)."""

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() != QEvent.Type.ToolTip or not isinstance(event, QHelpEvent):
            return False
        header = watched.parent()
        if not isinstance(header, QHeaderView):
            return False
        logical = header.logicalIndexAt(event.pos())
        model = header.model()
        if logical < 0 or model is None:
            return False
        title = str(model.headerData(logical, header.orientation()) or "")
        room = header.sectionSize(logical) - TITLE_PADDING
        if not title or QFontMetrics(header.font()).horizontalAdvance(title) <= room:
            return False
        own = model.headerData(logical, header.orientation(), Qt.ItemDataRole.ToolTipRole)
        general = str(own or header.toolTip())
        text = f"{title}\n{general}" if general and general != title else title
        QToolTip.showText(event.globalPos(), text, header)
        return True


def explain_cut_titles(header: QHeaderView) -> None:
    """A title too long for its section ends in an ellipsis and shows whole on hover.

    ``TableFitter`` and ``PersistentTableBehavior`` do this for their tables; any other table
    with column titles calls it itself."""

    header.setTextElideMode(Qt.TextElideMode.ElideRight)
    _watch(header.viewport(), _ElidedTitleTooltips, header.parentWidget())


def fitter_for(table: QTableView) -> TableFitter | None:
    """The fitter keeping ``table`` fitted, if it has one."""

    return table.horizontalHeader().findChild(TableFitter, "tableFitter")


def show_column(table: QTableView, column: int, shown: bool) -> None:
    """Show or hide a column because the person chose so in a Columns menu."""

    fitter = fitter_for(table)
    if fitter is None:
        table.horizontalHeader().setSectionHidden(column, not shown)
    else:
        fitter.show_column(column, shown)


def add_fit_action(menu: QMenu, table: QTableView) -> QAction | None:
    """Add **Fit columns to the window** to a header menu (when the table is fitted)."""

    fitter = fitter_for(table)
    if fitter is None:
        return None
    action = menu.addAction(words.LIBRARY_FIT_COLUMNS())
    action.setObjectName("fitColumnsAction")
    action.setToolTip(words.LIBRARY_FIT_COLUMNS_TIP())
    action.setEnabled(fitter.changed_by_hand)
    action.triggered.connect(fitter.reset)
    return action


def install_fit_menu(table: QTableView) -> None:
    """A header menu with **Fit columns to the window**, for a fitted table whose header has no
    menu of its own (Library and the Albums list add the action to theirs)."""

    header = table.horizontalHeader()
    if header.contextMenuPolicy() != Qt.ContextMenuPolicy.DefaultContextMenu:
        return
    header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

    def show(position: QPoint) -> None:
        menu = QMenu(header)
        menu.setObjectName("tableFitMenu")
        add_fit_action(menu, table)
        menu.exec(header.mapToGlobal(position))

    header.customContextMenuRequested.connect(show)


def fit_table(
    table: QTableView,
    fit: TableFit,
    *,
    default_widths: Sequence[int] = (),
    user_widths: Mapping[int, int] | None = None,
    menu: bool = True,
) -> TableFitter:
    """Fit ``table`` (a table without remembered widths; ``PersistentTableBehavior`` takes
    ``fit=`` for the others)."""

    fitter = TableFitter(table, fit, default_widths=default_widths, user_widths=user_widths)
    if menu:
        install_fit_menu(table)
    return fitter


__all__ = [
    "CELL_PADDING",
    "FIT_ACTION_TEXT",
    "ColumnRole",
    "ContentWidth",
    "FitColumn",
    "TableFit",
    "TableFitter",
    "add_fit_action",
    "explain_cut_titles",
    "fit_table",
    "fit_widths",
    "fitter_for",
    "install_fit_menu",
    "show_column",
]
