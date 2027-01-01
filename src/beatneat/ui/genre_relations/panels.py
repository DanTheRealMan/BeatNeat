"""Cards that frame the relationship views: title, controls, table view, legend, note and help.

Each panel holds one view (``panel.view``) and forwards its ``selection_changed`` and
``activated`` signals, so the section's shell can plug a panel in as it is: it listens for the
selection (``RelationSelection`` or None) and shows "Show N tracks". The panel adds:

* a **Table** button that swaps the chart for a sortable table of every figure (also the marks
  the chart folds or leaves out); choosing a row selects its mark;
* a **legend** of the families' colours, in words, and a **note** on anything folded or left out;
* **About this view**: the view's help in short paragraphs (``help.HELP``);
* the view's own controls: Artists or Albums (sankey), Find, Fit and zoom (network), Tidy or
  Radial and Expand all or Collapse all (tree), and the wheel's side list of subgenres and their
  top artists.

The cards reuse the Analytics card styles (``chartCard``); the few rules of their own (the
segmented buttons and the side list) are in :func:`panel_stylesheet`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from string import Template
from typing import Final

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QFontMetricsF,
    QIcon,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPixmap,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.messages import display_number, viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.charts import SortItem
from beatneat.ui.genre_palette import OTHER_SLOT, family_slots
from beatneat.ui.genre_relations.base import RelationView
from beatneat.ui.genre_relations.help import HELP, SUBTITLES, TITLES
from beatneat.ui.genre_relations.models import (
    RELATED_KINDS,
    SHARED_KINDS,
    GenreGraph,
    SankeyData,
    decade_name,
)
from beatneat.ui.genre_relations.network_view import GenreNetworkView, node_key
from beatneat.ui.genre_relations.sankey_layout import OTHER_FAMILIES
from beatneat.ui.genre_relations.sankey_view import GenreSankeyView
from beatneat.ui.genre_relations.style import (
    caption_font,
    colour,
    family_fill,
    tokens,
)
from beatneat.ui.genre_relations.tree_view import TaxonomyTreeView
from beatneat.ui.genre_relations.wheel_view import GenreWheelView, spoke_name
from beatneat.ui.local_choices import Choice, Suggestions, folded, listed_row, rank
from beatneat.ui.search_clear import enable_search_clear
from beatneat.ui.segment_width import keep_room_for_checked_words
from beatneat.ui.table_widgets import PersistentTableBehavior, remember_table_layout
from beatneat.ui.thread_lifetime import DestructionGuard
from beatneat.ui.widget_paint import widget_painter
from beatneat.ui.wrapping_row import WrappingRowLayout

_PANEL_RULES: Final = Template(
    """
    QPushButton[genreSegment="true"] {
        color: $text2;
        background: transparent;
        border: 1px solid $line;
        padding: 3px 10px;
        min-height: 22px;
    }
    QPushButton[genreSegment="true"]:hover {
        color: $text;
        background: $raised;
    }
    QPushButton[genreSegment="true"]:checked {
        color: $text;
        background: $accent_bg;
        border-color: $accent;
        font-weight: 600;
    }
    QPushButton[genreSegment="true"]:disabled {
        color: $muted;
        background: transparent;
        border-color: $line;
    }
    QPushButton[genreSegment="true"]:focus {
        border: 2px solid $focus;
    }
    QWidget#genreRelationView, QWidget#genreFamilyLegend, QStackedWidget#genreRelationStack,
    QWidget#genreRelationBody {
        background: transparent;
        border: 0;
    }
    QTreeWidget#genreWheelList {
        background: $surface;
        border: 1px solid $line;
        border-radius: 6px;
    }
    QLabel#genreRelationsHelp {
        color: $text2;
    }
    """
)


def panel_stylesheet(theme: str) -> str:
    return _PANEL_RULES.substitute(tokens(theme)).strip() + "\n"


class FamilyLegend(QWidget):
    """The families' colours in words: a dot and a name per family, wrapped across lines."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("genreFamilyLegend")
        self._entries: list[tuple[str, int]] = []
        self._theme: str | None = None
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)

    def set_entries(self, entries: Sequence[tuple[str, int]]) -> None:
        self._entries = list(entries)
        self.setAccessibleName(
            words.GRELATIONS_FAMILIES(names=", ".join(name for name, _slot in self._entries))
        )
        if viewing_draft():
            self.setToolTip(self.accessibleName())
        self.updateGeometry()
        self.update()

    def entries(self) -> list[tuple[str, int]]:
        return list(self._entries)

    def set_theme(self, theme: str | None) -> None:
        self._theme = theme
        self.update()

    def _theme_name(self) -> str:
        if self._theme:
            return self._theme
        from beatneat.ui.documentation_rendering import documentation_theme

        return documentation_theme(self)

    def _rows(self, width: float) -> list[list[tuple[str, int, float]]]:
        metrics = QFontMetricsF(caption_font(self.font()))
        rows: list[list[tuple[str, int, float]]] = [[]]
        used = 0.0
        for name, slot in self._entries:
            if viewing_draft():
                name = metrics.elidedText(name, Qt.TextElideMode.ElideRight, max(0.0, width - 32))
            item = 16 + metrics.horizontalAdvance(name) + 16
            if rows[-1] and used + item > width:
                rows.append([])
                used = 0.0
            rows[-1].append((name, slot, item))
            used += item
        return rows if rows[0] else []

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        line = QFontMetricsF(caption_font(self.font())).height() + 6
        return int(len(self._rows(float(max(1, width)))) * line)

    def sizeHint(self) -> QSize:
        return QSize(400, self.heightForWidth(400))

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.setMinimumHeight(self.heightForWidth(self.width()))

    def paintEvent(self, event: QPaintEvent) -> None:
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            theme = self._theme_name()
            font = caption_font(self.font())
            painter.setFont(font)
            line = QFontMetricsF(font).height() + 6
            for row_index, row in enumerate(self._rows(float(self.width()))):
                x = 0.0
                y = row_index * line
                for name, slot, width in row:
                    # The swatch carries the family's pattern too (never colour alone).
                    family_fill(
                        painter,
                        QRectF(x, y + line / 2 - 6, 12, 12),
                        theme,
                        slot,
                        radius=2,
                    )
                    painter.setPen(colour(theme, "text2"))
                    painter.drawText(
                        QRectF(x + 16, y, width - 16, line),
                        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                        name,
                    )
                    x += width


_CHIPS: dict[tuple[str, int, float], QIcon] = {}


def family_chip(theme: str, slot: int, ratio: float = 2.0) -> QIcon:
    """A 12 x 12 family swatch (fill and pattern, radius 2) for a table cell."""

    key = (theme, slot, ratio)
    icon = _CHIPS.get(key)
    if icon is None:
        pixmap = QPixmap(round(12 * ratio), round(12 * ratio))
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        family_fill(painter, QRectF(0, 0, 12, 12), theme, slot, radius=2)
        painter.end()
        icon = QIcon(pixmap)
        _CHIPS[key] = icon
    return icon


# These are the original saved column IDs. Only the header displays a translation.
_HEADERS = {
    field.text: field
    for field in (
        words.GRELATIONS_ARTISTS,
        words.GRELATIONS_ALBUMS,
        words.GRELATIONS_HEADER_FAMILY,
        words.GRELATIONS_HEADER_SUBGENRE,
        words.GRELATIONS_HEADER_ARTIST,
        words.GRELATIONS_HEADER_TRACKS,
        words.GRELATIONS_HEADER_LINKS,
        words.GRELATIONS_HEADER_STRONGEST,
        words.GRELATIONS_HEADER_LINKED,
        words.GRELATIONS_HEADER_TOP,
        words.GRELATIONS_HEADER_ROW,
        words.GRELATIONS_HEADER_FROM_DECADE,
        words.GRELATIONS_HEADER_FROM_FAMILY,
        words.GRELATIONS_HEADER_TO_DECADE,
        words.GRELATIONS_HEADER_TO_FAMILY,
        words.GRELATIONS_HEADER_MEMBERS,
    )
}
_MOVEMENTS = {
    field.text: field
    for field in (
        words.GRELATIONS_ROW_TOTAL,
        words.GRELATIONS_ROW_MOVED,
        words.GRELATIONS_ROW_STAYED,
    )
}


class RelationTable(QTableWidget):
    """Every figure of a view as a sortable table; choosing a row selects its mark."""

    row_chosen = Signal(str)
    clear_requested = Signal()

    def __init__(self, parent: QWidget | None = None, *, list_id: str = "") -> None:
        super().__init__(parent)
        self.setObjectName("chartTable")
        self._list_id = list_id
        self._list_layout: PersistentTableBehavior | None = None
        self._layout_headers: tuple[str, ...] = ()
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSortingEnabled(True)
        self.verticalHeader().setVisible(False)
        self.setAlternatingRowColors(False)
        self._keys: list[str] = []
        self.itemSelectionChanged.connect(self._chosen)

    def set_rows(
        self,
        headers: Sequence[str],
        rows: Sequence[Sequence[object]],
        keys: Sequence[str],
        *,
        chips: Mapping[str, int] | None = None,
        folded: Mapping[str, int] | None = None,
        theme: str = "midnight",
    ) -> None:
        """The rows; a family named in a family column gets its colour chip, with its pattern
        (design system v7), beside its name."""
        if self._list_layout is not None and self._layout_headers != tuple(headers):
            self._list_layout.release()
            self._list_layout = None
        self._layout_headers = tuple(headers)
        self.setSortingEnabled(False)
        self.blockSignals(True)
        self.clear()
        self._keys = list(keys)
        self.setColumnCount(len(headers))
        self.setRowCount(len(rows))
        self.setHorizontalHeaderLabels(
            [_HEADERS[key]() if key in _HEADERS else key for key in headers]
        )
        family_columns = {
            index for index, title in enumerate(headers) if title.lower().endswith("family")
        }
        for row_index, row in enumerate(rows):
            for column, value in enumerate(row):
                if isinstance(value, int | float) and not isinstance(value, bool):
                    number = display_number(value) if viewing_draft() else f"{value:,}"
                    item: QTableWidgetItem = SortItem(number, float(value), row_index)
                    item.setTextAlignment(
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                    )
                else:
                    text = str(value)
                    if headers[column] == "Subgenre" and folded and keys[row_index] in folded:
                        text = words.GRELATIONS_MORE(n=folded[keys[row_index]])
                    elif headers[column] in {"From decade", "To decade"}:
                        text = decade_name(text)
                    elif headers[column] == "Row" and text in _MOVEMENTS:
                        text = _MOVEMENTS[text]()
                    item = SortItem(text, str(value).casefold(), row_index)
                    slot = (chips or {}).get(str(value)) if column in family_columns else None
                    if slot is not None:
                        item.setIcon(family_chip(theme, slot))
                self.setItem(row_index, column, item)
        self.setSortingEnabled(True)
        if self._list_layout is None:
            header = self.horizontalHeader()
            for logical in range(header.count()):
                header.moveSection(header.visualIndex(logical), logical)
            header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
            header.setStretchLastSection(True)
            if self._list_id and headers:
                self._list_layout = remember_table_layout(
                    self,
                    getattr(self.window(), "_session_factory", None),
                    self._list_id,
                    column_ids=tuple(headers),
                )
        self.blockSignals(False)

    def key_of_row(self, table_row: int) -> str:
        item = self.item(table_row, 0)
        if item is None:
            return ""
        index = item.data(int(Qt.ItemDataRole.UserRole) + 2)
        figure = int(index) if isinstance(index, int) else table_row
        return self._keys[figure] if 0 <= figure < len(self._keys) else ""

    def select_key(self, key: str | None) -> None:
        self.blockSignals(True)
        self.clearSelection()
        if key:
            for table_row in range(self.rowCount()):
                if self.key_of_row(table_row) == key:
                    self.selectRow(table_row)
                    break
        self.blockSignals(False)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        # Qt sends no selection change for a plain click on the highlighted
        # row. It still replaces picks made with Ctrl, including in other views.
        item = self.itemAt(event.position().toPoint())
        reselect = (
            event.button() == Qt.MouseButton.LeftButton
            and event.modifiers() == Qt.KeyboardModifier.NoModifier
            and item is not None
            and item.isSelected()
        )
        super().mousePressEvent(event)
        if reselect:
            self._chosen()

    def _chosen(self) -> None:
        rows = {index.row() for index in self.selectedIndexes()}
        # Qt deselects the current row on Ctrl+click. Forward its key so the
        # shared selection toggles just that row, leaving the other picks alone.
        if not rows and not QApplication.keyboardModifiers() & Qt.KeyboardModifier.ControlModifier:
            self.clear_requested.emit()
            return
        key = self.key_of_row(min(rows) if rows else self.currentRow())
        if key:
            self.row_chosen.emit(key)
        else:
            self.clear_requested.emit()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.clear_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class _HelpLabel(QLabel):
    """Keep expanded paragraphs readable when the plot and its help share a short card."""

    def event(self, event: QEvent) -> bool:
        handled = super().event(event)
        if self.isVisible() and (
            event.type() in (QEvent.Type.Show, QEvent.Type.FontChange, QEvent.Type.StyleChange)
            or (isinstance(event, QResizeEvent) and event.oldSize().width() != self.width())
        ):
            # QLabel clamps heightForWidth to its previous minimum. Release that before
            # measuring at the allocated width so a wider card gives space back to the plot.
            self.setMinimumHeight(0)
            self.setMinimumHeight(max(0, self.heightForWidth(self.width())))
        return handled


class RelationPanel(QFrame):
    """A card around one view (see the module)."""

    selection_changed = Signal(object)
    activated = Signal(object)

    def __init__(self, view: RelationView, name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.view = view
        self.name = name
        self._theme: str | None = None
        self._styled_theme = ""
        self.setObjectName("chartCard")
        self.setProperty("genreView", name)
        self.setAccessibleName(TITLES[name]())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(8)
        header = QHBoxLayout()
        header.setSpacing(8)
        self.title_label = QLabel(TITLES[name]())
        self.title_label.setObjectName("chartCardTitle")
        self.title_label.setWordWrap(viewing_draft())
        header.addWidget(self.title_label, 1)
        self.toolbar = WrappingRowLayout() if viewing_draft() else QHBoxLayout()
        self.toolbar.setSpacing(6)
        header.addLayout(self.toolbar)
        # Without its title (inside the explorer) the room goes here, so the toolbar's buttons
        # keep their own widths instead of spreading across the card (see set_framed).
        header.addStretch(0)
        self._header = header
        self.table_button = QPushButton(words.GRELATIONS_TABLE())
        self.table_button.setObjectName("chartTableButton")
        self.table_button.setProperty("kind", "quiet")
        self.table_button.setCheckable(True)
        self.table_button.setAccessibleName(words.GRELATIONS_TABLE_NAME(view=TITLES[name]()))
        self.table_button.setToolTip(words.GRELATIONS_TABLE_TIP())
        self.table_button.toggled.connect(self.show_table)
        header.addWidget(self.table_button)
        layout.addLayout(header)
        self.subtitle_label = QLabel(SUBTITLES[name]())
        self.subtitle_label.setObjectName("chartCardSubtitle")
        self.subtitle_label.setWordWrap(True)
        layout.addWidget(self.subtitle_label)
        self.stack = QStackedWidget()
        self.stack.setObjectName("genreRelationStack")
        self.body = QWidget()
        self.body.setObjectName("genreRelationBody")
        self.body_layout = QHBoxLayout(self.body)
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(12)
        self.body_layout.addWidget(view, 1)
        self.table = RelationTable(list_id=f"genre-relations-{name}")
        self.stack.addWidget(self.body)
        self.stack.addWidget(self.table)
        layout.addWidget(self.stack, 1)
        self.legend = FamilyLegend()
        layout.addWidget(self.legend)
        self.note_label = QLabel("")
        self.note_label.setObjectName("chartCardNote")
        self.note_label.setWordWrap(True)
        self.note_label.hide()
        layout.addWidget(self.note_label)
        self.help_button = QPushButton(words.GRELATIONS_ABOUT())
        self.help_button.setObjectName("genreRelationsHelpButton")
        self.help_button.setProperty("kind", "quiet")
        self.help_button.setCheckable(True)
        self.help_label = _HelpLabel("\n\n".join(paragraph() for paragraph in HELP[name]))
        self.help_label.setObjectName("genreRelationsHelp")
        self.help_label.setWordWrap(True)
        self.help_label.hide()
        self.help_button.toggled.connect(self.help_label.setVisible)
        help_row = QHBoxLayout()
        help_row.addWidget(self.help_button)
        help_row.addStretch(1)
        layout.addLayout(help_row)
        layout.addWidget(self.help_label)
        # Deleting the card deletes the view without telling it: let its jobs go first.
        self._guard = DestructionGuard(self, view.release_threads)
        # During a new figure's layout the table and drawing still have the old hit targets.
        view.layout_pending.connect(lambda: self.stack.setEnabled(False))
        view.layout_ready.connect(self.refresh)
        view.layout_ready.connect(lambda: self.stack.setEnabled(True))
        view.selection_changed.connect(self._view_selection)
        view.activated.connect(self.activated)
        self.table.row_chosen.connect(self._row_chosen)
        self.table.clear_requested.connect(view.clear_selection)
        self._apply_style()

    def set_framed(self, framed: bool) -> None:
        """With a frame and a title (a card of its own), or without (inside the Genre explorer,
        whose shell draws the title)."""

        self.setObjectName("chartCard" if framed else "genreRelationsBody")
        self.title_label.setVisible(framed)
        self.subtitle_label.setVisible(framed)
        # Inside the explorer its shared bar's Table opens this table (one Table per view, in
        # the place every view has it).
        self.table_button.setVisible(framed)
        self._header.setStretch(2, 0 if framed else 1)
        margins = (16, 14, 16, 12) if framed else (0, 0, 0, 0)
        layout = self.layout()
        if layout is not None:
            layout.setContentsMargins(*margins)
        self.style().unpolish(self)
        self.style().polish(self)

    # ---- theme ----------------------------------------------------------------------------------
    def set_theme(self, theme: str | None) -> None:
        self._theme = theme
        self.view.set_theme(theme)
        self.legend.set_theme(theme)
        self._apply_style()

    def theme(self) -> str:
        return self._theme or self.view.theme()

    def _apply_style(self) -> None:
        theme = self.theme()
        if theme != self._styled_theme:
            self._styled_theme = theme
            self.setStyleSheet(panel_stylesheet(theme))

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange:
            self._apply_style()

    # ---- table, legend, note --------------------------------------------------------------------
    def show_table(self, table: bool) -> None:
        if table:
            self.refresh_table()
        self.stack.setCurrentIndex(1 if table else 0)
        if self.table_button.isChecked() != table:
            self.table_button.setChecked(table)

    def showing_table(self) -> bool:
        return self.stack.currentIndex() == 1

    def refresh(self) -> None:
        self.legend.set_entries(self.legend_entries())
        note = self.view.note()
        self.note_label.setText(note)
        self.note_label.setVisible(bool(note))
        if self.showing_table():
            self.refresh_table()

    def refresh_table(self) -> None:
        headers, rows, keys = self.view.table()
        folded = self.view.folded_counts() if isinstance(self.view, TaxonomyTreeView) else {}
        self.table.set_rows(
            headers,
            rows,
            keys,
            chips=dict(self.legend_entries()),
            folded=folded,
            theme=self.theme(),
        )
        self.table.select_key(self.view.selected_key())

    def legend_entries(self) -> list[tuple[str, int]]:
        return []

    def _view_selection(self, selection: object) -> None:
        self.table.select_key(self.view.selected_key())
        self.selection_changed.emit(selection)

    def _row_chosen(self, key: str) -> None:
        self.view.select_key(key)

    def segment(self, labels: Sequence[str], tooltips: Sequence[str]) -> list[QPushButton]:
        """Two or more exclusive buttons in the toolbar (the first one checked)."""

        group = QButtonGroup(self)
        group.setExclusive(True)
        buttons = []
        for index, (label, tip) in enumerate(zip(labels, tooltips, strict=True)):
            button = QPushButton(label)
            button.setProperty("genreSegment", True)
            button.setCheckable(True)
            button.setChecked(index == 0)
            button.setToolTip(tip)
            keep_room_for_checked_words(button, 20)  # bold when checked (padding 10 px a side)
            group.addButton(button, index)
            self.toolbar.addWidget(button)
            buttons.append(button)
        return buttons


class SankeyPanel(RelationPanel):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(GenreSankeyView(), "sankey", parent)
        self.sankey: GenreSankeyView = self.view  # type: ignore[assignment]
        self._artists: SankeyData | None = None
        self._albums: SankeyData | None = None
        self.artists_button, self.albums_button = self.segment(
            (words.GRELATIONS_ARTISTS(), words.GRELATIONS_ALBUMS()),
            (
                words.GRELATIONS_ARTISTS_TIP(),
                words.GRELATIONS_ALBUMS_TIP(),
            ),
        )
        self.artists_button.toggled.connect(self._unit_toggled)
        self.albums_button.toggled.connect(self._unit_toggled)
        self.all_button, self.changes_button = self.segment(
            (words.GRELATIONS_ALL(), words.GRELATIONS_CHANGES()),
            (
                words.GRELATIONS_ALL_TIP(),
                words.GRELATIONS_CHANGES_TIP(),
            ),
        )
        self.changes_button.toggled.connect(self._changes_toggled)

    def set_data(self, artists: SankeyData | None, albums: SankeyData | None = None) -> None:
        self._artists = artists
        self._albums = albums
        self.albums_button.setEnabled(albums is not None)
        self._show("albums" if self.albums_button.isChecked() and albums else "artists")

    def _changes_toggled(self, checked: bool) -> None:
        self.sankey.set_changes_only(checked)
        self.refresh()

    def _unit_toggled(self, checked: bool) -> None:
        if checked:
            self._show("albums" if self.albums_button.isChecked() else "artists")

    def _show(self, unit: str) -> None:
        data = self._albums if unit == "albums" and self._albums is not None else self._artists
        self.sankey.set_data(data)

    def unit(self) -> str:
        return "albums" if self.albums_button.isChecked() else "artists"

    def legend_entries(self) -> list[tuple[str, int]]:
        plan = self.sankey.sankey_plan()
        if plan is None:
            return []
        slots = family_slots(plan.families, plan.neutral)
        present = {node.family for node in plan.nodes.values()}
        entries = [(family, slots[family]) for family in plan.families if family in present]
        if OTHER_FAMILIES in present and any(node.other for node in plan.nodes.values()):
            entries.append((words.GRELATIONS_OTHER(), OTHER_SLOT))
        return entries


class WheelPanel(RelationPanel):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(GenreWheelView(), "wheel", parent)
        self.wheel: GenreWheelView = self.view  # type: ignore[assignment]
        self.shared_button, self.related_button = self.segment(
            (words.GRELATIONS_SHARED(), words.GRELATIONS_RELATED()),
            (
                words.GRELATIONS_SHARED_TIP(),
                words.GRELATIONS_RELATED_TIP(),
            ),
        )
        self.related_button.toggled.connect(self._links)
        self.side_list = QTreeWidget()
        self.side_list.setObjectName("genreWheelList")
        self.side_list.setHeaderHidden(True)
        self.side_list.setColumnCount(1)
        self.side_list.setMouseTracking(True)
        self.side_list.setMinimumWidth(240)
        self.side_list.setMaximumWidth(340)
        self.side_list.setAccessibleName(words.GRELATIONS_WHEEL_LIST())
        self.side_list.setWordWrap(True)
        self.body_layout.addWidget(self.side_list)
        self._items: dict[str, QTreeWidgetItem] = {}
        self.side_list.itemEntered.connect(self._list_hover)
        self.side_list.itemClicked.connect(self._list_click)
        self.wheel.hovered.connect(self._wheel_hover)
        self.wheel.selection_changed.connect(lambda _selection: self._sync_list())

    def set_data(self, graph: GenreGraph | None) -> None:
        kinds = graph.link_kinds() if graph is not None else frozenset()
        self.shared_button.setEnabled(bool(kinds & SHARED_KINDS))
        self.related_button.setEnabled(bool(kinds & RELATED_KINDS))
        related = bool(kinds & RELATED_KINDS) and (
            self.related_button.isChecked() or not kinds & SHARED_KINDS
        )
        # The checked button always says which lines are drawn (only relations: Related).
        for button, checked in (
            (self.related_button, related),
            (self.shared_button, not related),
        ):
            button.blockSignals(True)
            button.setChecked(checked)
            button.blockSignals(False)
        self.wheel._kinds = RELATED_KINDS if related else None
        self.wheel.set_data(graph)

    def _links(self, related: bool) -> None:
        self.wheel.set_link_kinds(RELATED_KINDS if related else None)

    def legend_entries(self) -> list[tuple[str, int]]:
        plan = self.wheel.wheel_plan()
        if plan is None:
            return []
        return [(arc.family, arc.slot) for arc in plan.families]

    def refresh(self) -> None:
        super().refresh()
        self._fill_list()

    def _fill_list(self) -> None:
        from beatneat.ui.genre_relations.wheel_view import family_key

        plan = self.wheel.wheel_plan()
        self.side_list.clear()
        self._items = {}
        if plan is None:
            return
        spokes = {spoke.key: spoke for spoke in plan.spokes}
        for arc in plan.families:
            family_item = QTreeWidgetItem(
                [words.GRELATIONS_WHEEL_FAMILY(family=arc.family, n=arc.tracks)]
            )
            family_item.setToolTip(0, family_item.text(0))
            family_item.setData(0, Qt.ItemDataRole.UserRole, family_key(arc.family))
            font = family_item.font(0)
            font.setWeight(font.Weight.DemiBold)
            family_item.setFont(0, font)
            self.side_list.addTopLevelItem(family_item)
            self._items[family_key(arc.family)] = family_item
            for spoke_id in arc.spokes:
                spoke = spokes[spoke_id]
                artists = ", ".join(spoke.top_artists[:3])
                text = spoke_name(spoke) + (f" — {artists}" if artists else "")
                child = QTreeWidgetItem([text])
                child.setToolTip(0, text)
                child.setData(0, Qt.ItemDataRole.UserRole, spoke.key)
                family_item.addChild(child)
                self._items[spoke.key] = child
            family_item.setExpanded(True)

    def _list_hover(self, item: QTreeWidgetItem, _column: int) -> None:
        key = item.data(0, Qt.ItemDataRole.UserRole)
        if isinstance(key, str):
            self.wheel.set_hover(key)

    def _list_click(self, item: QTreeWidgetItem, _column: int) -> None:
        key = item.data(0, Qt.ItemDataRole.UserRole)
        if isinstance(key, str):
            self.wheel.select_key(key)

    def _wheel_hover(self, key: object) -> None:
        item = self._items.get(key) if isinstance(key, str) else None
        if item is not None:
            self.side_list.scrollToItem(item, QAbstractItemView.ScrollHint.EnsureVisible)

    def _sync_list(self) -> None:
        key = self.wheel.selected_key()
        self.side_list.blockSignals(True)
        self.side_list.clearSelection()
        item = self._items.get(key) if key else None
        if item is not None:
            item.setSelected(True)
            self.side_list.scrollToItem(item)
        self.side_list.blockSignals(False)


class NetworkPanel(RelationPanel):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(GenreNetworkView(), "network", parent)
        self.network: GenreNetworkView = self.view  # type: ignore[assignment]
        self.find_edit = QLineEdit()
        self.find_edit.setObjectName("genreNetworkFind")
        self.find_edit.setPlaceholderText(words.GRELATIONS_FIND())
        enable_search_clear(self.find_edit)
        self.find_edit.setAccessibleName(words.GRELATIONS_FIND_NAME())
        self.find_edit.setToolTip(words.GRELATIONS_FIND_NAME())
        self.find_edit.setMaximumWidth(320 if viewing_draft() else 220)
        self.find_edit.textChanged.connect(self._find)
        self.find_edit.returnPressed.connect(self._find_select)
        self.ranked = Suggestions(self.find_edit, self._ranked, self._choose_match, existing=True)
        self.toolbar.addWidget(self.find_edit)
        self.matches_label = QLabel("")
        self.matches_label.setObjectName("chartCardNote")
        self.toolbar.addWidget(self.matches_label)
        self.network.layout_ready.connect(lambda: self._find(self.find_edit.text()))
        self.fit_button = QPushButton(words.GRELATIONS_FIT())
        self.fit_button.setProperty("kind", "quiet")
        self.fit_button.setToolTip(words.GRELATIONS_NETWORK_FIT())
        self.fit_button.clicked.connect(self.network.fit)
        self.toolbar.addWidget(self.fit_button)

    def set_data(self, graph: GenreGraph | None) -> None:
        self.ranked.dismiss()
        self.network.set_data(graph)
        self._find(self.find_edit.text())

    def _choose_match(self, option: Choice) -> None:
        self.network.select_key(option.value)

    def _ranked(self, _query: str) -> list[Choice]:
        plan = self.network.network_plan()
        if plan is None:
            return []
        # The view's search also pans and sets hover. Leave it alone while typing.
        typed = _query.strip()
        needle = folded(typed)
        if not needle:
            return []
        nodes = sorted(
            (node for node in plan.nodes if needle in folded(node.label)),
            key=lambda node: (rank(typed, (node.label,)), -node.tracks, node.label, node.key),
        )
        return [
            Choice(
                f"{node.label} ({display_number(node.tracks)})",
                node_key(node.key),
                names=(node.label,),
            )
            for node in nodes
        ]

    def _find(self, text: str) -> None:
        matches = self._ranked(text) if self.find_edit.isModified() else self.network.search(text)
        if not text.strip():
            self.matches_label.setText("")
        elif matches:
            self.matches_label.setText(words.GRELATIONS_FOUND(n=len(matches)))
        else:
            self.matches_label.setText(words.GRELATIONS_NONE())

    def _find_select(self) -> None:
        text = self.find_edit.text()
        matches = self._ranked(text)
        row = listed_row(text.strip(), [(match.names, match.value) for match in matches])
        if row >= 0:
            self._choose_match(matches[row])

    def legend_entries(self) -> list[tuple[str, int]]:
        plan = self.network.network_plan()
        graph = self.network._graph
        if plan is None or graph is None:
            return []
        slots = family_slots(graph.family_names(), graph.neutral)
        present = {node.family for node in plan.nodes}
        return [(family, slots[family]) for family in graph.family_names() if family in present]


class TreePanel(RelationPanel):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(TaxonomyTreeView(), "tree", parent)
        self.tree: TaxonomyTreeView = self.view  # type: ignore[assignment]
        self.tidy_button, self.radial_button = self.segment(
            (words.GRELATIONS_TIDY(), words.GRELATIONS_RADIAL()),
            (words.GRELATIONS_TIDY_TIP(), words.GRELATIONS_RADIAL_TIP()),
        )
        self.tidy_button.toggled.connect(self._mode_toggled)
        self.radial_button.toggled.connect(self._mode_toggled)
        self.expand_button = QPushButton(words.GRELATIONS_EXPAND())
        self.expand_button.setProperty("kind", "quiet")
        self.expand_button.clicked.connect(self.tree.expand_all)
        self.toolbar.addWidget(self.expand_button)
        self.collapse_button = QPushButton(words.GRELATIONS_COLLAPSE())
        self.collapse_button.setProperty("kind", "quiet")
        self.collapse_button.clicked.connect(self.tree.collapse_all)
        self.toolbar.addWidget(self.collapse_button)
        self.fit_button = QPushButton(words.GRELATIONS_FIT())
        self.fit_button.setProperty("kind", "quiet")
        self.fit_button.setToolTip(words.GRELATIONS_TREE_FIT())
        self.fit_button.clicked.connect(self.tree.fit)
        self.fit_button.setVisible(False)
        self.toolbar.addWidget(self.fit_button)

    def set_data(self, graph: GenreGraph | None) -> None:
        self.tree.set_data(graph)

    def _mode_toggled(self, checked: bool) -> None:
        if checked:
            radial = self.radial_button.isChecked()
            self.fit_button.setVisible(radial)
            self.tree.set_mode("radial" if radial else "tidy")

    def legend_entries(self) -> list[tuple[str, int]]:
        model = self.tree._model
        if model is None:
            return []
        return [
            (item.label, item.slot)
            for item in (model.items[key] for key in model.items["root"].children)
        ]


__all__ = [
    "FamilyLegend",
    "NetworkPanel",
    "RelationPanel",
    "RelationTable",
    "SankeyPanel",
    "TreePanel",
    "WheelPanel",
    "panel_stylesheet",
]
