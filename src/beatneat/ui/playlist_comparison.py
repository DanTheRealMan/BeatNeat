"""One playlist before and after a change, in one table: "Now in Plex → After" (0.9.9).

``compare_orders`` puts both orders together: the new order, with every song that leaves shown
where it is now. A song counts as moved only when it really changes its place among the songs that
stay (the longest run in the old order stays put), so one song moved to the top is one change.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QPersistentModelIndex,
    QSignalBlocker,
    Qt,
)
from PySide6.QtGui import QColor, QFont, QIcon, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import normalize_path
from beatneat.messages import display_number, viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.action_icons import action_icon
from beatneat.ui.table_fit import TableFit, fit_table
from beatneat.ui.table_widgets import remember_table_layout
from beatneat.ui.theme import THEME_TOKENS
from beatneat.ui.tool_chips import CountChip, CountChips

type Document = dict[str, Any]

ALL: Final = "all"
KINDS: Final = {
    "added": (words.RECIPE_PREVIEW_ADDED, "add", "ok"),
    "removed": (words.RECIPE_PREVIEW_REMOVED, "remove", "danger"),
    "moved": (words.RECIPE_PREVIEW_MOVED, "sync", "accent2"),
    "kept": (words.RECIPE_PREVIEW_KEPT, "check", "muted"),
}
_COLUMNS: Final = (
    words.PLEX_PLAYLISTS_COLUMN_NOW,
    words.PLEX_PLAYLISTS_COLUMN_AFTER,
    words.RECIPE_EDITOR_TRACK,
    words.RECIPE_EDITOR_ARTIST,
    words.RECIPE_EDITOR_CHANGE,
    words.RECIPE_EDITOR_KEY,
    words.RECIPE_EDITOR_BPM,
    words.RECIPE_EDITOR_ENERGY,
)
NOW, AFTER, TRACK, ARTIST, CHANGE, KEY, BPM, ENERGY = range(len(_COLUMNS))
_NUMBERS: Final = frozenset({NOW, AFTER, BPM, ENERGY})
_FIT: Final = TableFit(elastic={TRACK: 10, ARTIST: 6}, weights={TRACK: 2.0, ARTIST: 1.0})
_ALIGNED: Final = int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)


@dataclass(frozen=True, slots=True)
class OrderRow:
    """One song: what happens to it and its places (from 1; None: it is not there)."""

    kind: str
    now: int | None
    after: int | None
    track: Mapping[str, Any]


def _key(track: Mapping[str, Any]) -> str:
    """A song's identity: its Plex key, or its path in a playlist file."""

    return str(track["rating_key"]) if "rating_key" in track else normalize_path(track["path"])


def compare_orders(
    before: Sequence[Mapping[str, Any]], after: Sequence[Mapping[str, Any]]
) -> tuple[list[OrderRow], dict[str, int]]:
    """The rows of the comparison and how many songs are added, removed, moved and kept."""

    old = {_key(track): place for place, track in enumerate(before, 1)}
    new = {_key(track) for track in after}
    leaving = [(place, track) for place, track in enumerate(before, 1) if _key(track) not in new]
    rows: list[OrderRow] = []
    shown = 0
    for position, track in enumerate(after, 1):
        place = old.get(_key(track))
        if place is None:
            rows.append(OrderRow("added", None, position, track))
            continue
        kept = place == position
        while kept and shown < len(leaving) and leaving[shown][0] < place:
            rows.append(OrderRow("removed", leaving[shown][0], None, leaving[shown][1]))
            shown += 1
        rows.append(OrderRow("kept" if kept else "moved", place, position, track))
    rows.extend(OrderRow("removed", place, None, track) for place, track in leaving[shown:])
    counts = dict.fromkeys(KINDS, 0)
    for row in rows:
        counts[row.kind] += 1
    return rows, counts


def measured_number(value: float | None) -> str:
    if value is None:
        return words.RECIPE_PREVIEW_UNKNOWN()
    formatted = f"{value:.4g}"
    if viewing_draft() and "." in formatted and "e" not in formatted:
        return display_number(value, decimals=len(formatted.partition(".")[2]))
    return formatted


def ordering_words(order: Mapping[str, Any], omitted: int, measured: int = 0) -> str:
    """How well keys, tempo and Energy follow each other in an order by key and energy."""

    transitions = order["measured_transitions"]
    parts = [
        words.RECIPE_PREVIEW_COMPATIBLE(count=order["compatible_transitions"], n=transitions)
        if transitions
        else words.RECIPE_EDITOR_NO_TRANSITIONS()
    ]
    if order["max_bpm_change"] is not None:
        parts.append(words.RECIPE_PREVIEW_TEMPO(value=measured_number(order["max_bpm_change"])))
    if order["max_energy_change"] is not None:
        parts.append(words.RECIPE_PREVIEW_ENERGY(value=measured_number(order["max_energy_change"])))
    if missing := order["missing_tracks"]:
        parts.append(words.RECIPE_PREVIEW_MISSING_TAIL(n=missing))
    if omitted:
        parts.append(words.RECIPE_PREVIEW_OMITTED(n=omitted))
    if measured:
        parts.append(words.RECIPE_PREVIEW_FROM_AUDIO(n=measured))
    return " · ".join(parts)


def _title(track: Mapping[str, Any]) -> str:
    return str(track.get("title") or track.get("path") or track.get("rating_key") or "")


class ComparisonModel(QAbstractTableModel):
    """The rows of one filter chip. Everything is worked out when a cell is drawn."""

    def __init__(self, view: QTableView) -> None:
        super().__init__(view)
        self._view = view
        self._all: list[OrderRow] = []
        self.filtered: list[OrderRow] = []
        self.offset = 0
        self.rows: list[OrderRow] = []
        self._icons: dict[tuple[str, bool], QIcon] = {}

    def show_rows(self, rows: list[OrderRow], kind: str) -> None:
        self._all = rows
        self.filtered = rows if kind == ALL else [row for row in rows if row.kind == kind]
        self.show_page(0)

    def show_page(self, offset: int) -> None:
        self.beginResetModel()
        self.offset = offset
        self.rows = self.filtered[offset : offset + 250]
        self.endResetModel()

    def show_kind(self, kind: str) -> None:
        self.show_rows(self._all, kind)

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(_COLUMNS)

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> object:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return _COLUMNS[section]()
        return None

    def data(
        self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.ItemDataRole.DisplayRole
    ) -> object:
        if not index.isValid():
            return None
        row, column = self.rows[index.row()], index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return self._text(row, column)
        if role == Qt.ItemDataRole.ToolTipRole:
            return self._tooltip(row, column)
        if role == Qt.ItemDataRole.DecorationRole and column == CHANGE:
            return self._icon(row.kind)
        if role == Qt.ItemDataRole.TextAlignmentRole and column in _NUMBERS:
            return _ALIGNED
        if role == Qt.ItemDataRole.FontRole and column == TRACK and row.kind == "removed":
            font = QFont(self._view.font())
            font.setStrikeOut(True)
            return font
        return None

    @staticmethod
    def _text(row: OrderRow, column: int) -> str:
        track = row.track
        if column in {NOW, AFTER}:
            place = row.now if column == NOW else row.after
            return "—" if place is None else display_number(place)
        if column == TRACK:
            return _title(track)
        if column == ARTIST:
            return str(track.get("artist") or "")
        if column == CHANGE:
            return KINDS[row.kind][0]()
        if row.kind == "removed":
            return ""
        if column == KEY:
            value = str(track.get("camelot_key") or words.RECIPE_PREVIEW_UNKNOWN())
        else:
            value = measured_number(track.get("bpm" if column == BPM else "energy"))
        # 0.8.64: a value measured from the audio because the file has no tag.
        if (name := {KEY: "key", BPM: "bpm"}.get(column)) is None:
            return value
        if name in (track.get("retained") or ()):
            return words.RECIPE_PREVIEW_UNVERIFIED(value=value)
        if name in (track.get("measured") or ()):
            return words.RECIPE_PREVIEW_MEASUREMENT(value=value)
        return value

    def _tooltip(self, row: OrderRow, column: int) -> str:
        track, text = row.track, self._text(row, column)
        if column == TRACK:
            place = f"Plex #{track['rating_key']}" if "rating_key" in track else track["path"]
            return f"{text}\n{place}"
        if column not in {KEY, BPM} or row.kind == "removed":
            return text
        if column == KEY and track.get("camelot_key") and track.get("musical_key"):
            text += "\n" + words.RECIPE_PREVIEW_STORED(key=track["musical_key"])
        name = "key" if column == KEY else "bpm"
        if name in (track.get("retained") or ()):
            return f"{text}\n{words.RECIPE_PREVIEW_RETAINED()}"
        if name in (track.get("measured") or ()):
            tag = (
                words.RECIPE_EDITOR_BPM()
                if name == "bpm"
                else words.RECIPE_EDITOR_KEY()
                if viewing_draft()
                else "key"
            )
            return f"{text}\n{words.RECIPE_PREVIEW_MEASURED(tag=tag)}"
        return text

    def _icon(self, kind: str) -> QIcon:
        dark = self._view.palette().color(QPalette.ColorRole.WindowText).lightnessF() >= 0.5
        icon = self._icons.get((kind, dark))
        if icon is None:
            _name, shape, tone = KINDS[kind]
            color = QColor(THEME_TOKENS["midnight" if dark else "light"][tone])
            icon = self._icons[(kind, dark)] = action_icon(shape, color=color, size=16)
        return icon


class PlaylistComparison(QWidget):
    """The heading, the filter chips, the table and a line about the selected song."""

    def __init__(self, factory: SessionFactory | None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("playlistComparison")
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        self.heading = _label("bodyStrong")
        column.addWidget(self.heading)
        self.chips = CountChips(
            (
                CountChip(ALL, words.PLEX_PLAYLISTS_ALL()),
                *(CountChip(kind, name()) for kind, (name, _icon, _tone) in KINDS.items()),
            )
        )
        self.chips.chosen.connect(self._filter)
        column.addWidget(self.chips)
        self.order_label = _label("caption")
        self.order_label.setAccessibleName(words.RECIPE_EDITOR_TRANSITIONS())
        column.addWidget(self.order_label)
        self.skipped = QPlainTextEdit()
        self.skipped.setReadOnly(True)
        self.skipped.setAccessibleName(words.PLAYLIST_SKIPPED_TITLE())
        self.skipped.setMaximumHeight(88)
        column.addWidget(self.skipped)
        self.pager = QWidget()
        row = QHBoxLayout(self.pager)
        row.setContentsMargins(0, 0, 0, 0)
        self.previous_page = QPushButton(words.M3U_PREVIOUS())
        self.next_page = QPushButton(words.M3U_NEXT())
        self.page_label = _label("caption")
        row.addWidget(self.previous_page)
        row.addWidget(self.page_label, 1)
        row.addWidget(self.next_page)
        self.previous_page.clicked.connect(lambda: self._turn(-250))
        self.next_page.clicked.connect(lambda: self._turn(250))
        column.addWidget(self.pager)
        self.table = QTableView()
        self.table.setObjectName("plexPlaylistOrder")
        self.table.setAccessibleName(words.RECIPE_EDITOR_CHANGES())
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().hide()
        self.model = ComparisonModel(self.table)
        self.table.setModel(self.model)
        for section, width in {
            NOW: 58,
            AFTER: 58,
            CHANGE: 118,
            KEY: 64,
            BPM: 72,
            ENERGY: 78,
        }.items():
            self.table.setColumnWidth(section, width)
        fit_table(self.table, _FIT)
        remember_table_layout(self.table, factory, "plex-playlist-comparison")
        self.table.setMinimumHeight(280)
        self.table.selectionModel().currentRowChanged.connect(lambda *_args: self._describe())
        self.empty_label = _label("caption")
        self.empty_label.setParent(self.table.viewport())
        self.empty_label.setProperty("settingsTransparent", True)
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        overlay = QVBoxLayout(self.table.viewport())
        overlay.addWidget(self.empty_label)
        column.addWidget(self.table, 1)
        self.caption = _label("caption")
        column.addWidget(self.caption)
        self.creating = False
        self.counts: dict[str, int] = {}
        self.clear("")

    @property
    def changes(self) -> int:
        """How many songs are added, removed or moved."""

        return sum(self.counts.get(kind, 0) for kind in ("added", "removed", "moved"))

    def clear(self, hint: str) -> None:
        """No comparison: the empty table says what to do."""

        self.show_orders((), (), heading=words.PLEX_PLAYLISTS_COMPARE_NONE(), empty=hint)

    def show_orders(
        self,
        before: Sequence[Document],
        after: Sequence[Document],
        *,
        heading: str,
        empty: str,
        creating: bool = False,
        ordering: str = "",
        prepared: tuple[list[OrderRow], dict[str, int]] | None = None,
        left_out: str = "",
    ) -> None:
        """Compare two orders. A new playlist (``creating``) has no place now and no changes to
        tell apart; ``ordering`` describes an order by key and energy and shows its columns."""

        rows, self.counts = prepared or compare_orders(before, after)
        self.skipped.setPlainText(left_out)
        self.skipped.setVisible(bool(left_out))
        self.creating = creating
        self.heading.setText(heading)
        self.chips.setVisible(bool(rows) and not creating)
        self.chips.set_counts({ALL: len(rows), **self.counts})
        if self.chips.value() != ALL and not self.counts.get(self.chips.value()):
            with QSignalBlocker(self.chips):
                self.chips.set_value(ALL)
        self.order_label.setText(ordering)
        self.order_label.setVisible(bool(ordering))
        for section in (NOW, CHANGE):
            self.table.setColumnHidden(section, creating)
        for section in (KEY, BPM, ENERGY):
            self.table.setColumnHidden(section, not ordering)
        self.empty_label.setText(empty)
        self.model.show_rows(rows, self.chips.value())
        self._describe()

    def _filter(self, kind: str) -> None:
        self.model.show_kind(kind)
        self._describe()

    def _turn(self, step: int) -> None:
        self.model.show_page(max(0, self.model.offset + step))
        self.table.scrollToTop()
        self._describe()

    def _describe(self) -> None:
        size, offset = len(self.model.filtered), self.model.offset
        self.pager.setVisible(size > 250)
        if size > 250:
            self.previous_page.setEnabled(offset > 0)
            self.next_page.setEnabled(offset + 250 < size)
            self.page_label.setText(
                words.PLAYLIST_PAGES(
                    first=f"{offset + 1:,}", last=f"{min(size, offset + 250):,}", total=f"{size:,}"
                )
            )
        self.empty_label.setVisible(not self.model.rows)
        index = self.table.currentIndex()
        self.caption.setVisible(index.isValid())
        if not index.isValid():
            self.caption.clear()
            return
        row = self.model.rows[index.row()]
        track = _title(row.track)
        now = "" if row.now is None else display_number(row.now)
        after = "" if row.after is None else display_number(row.after)
        if self.creating:
            text = words.PLEX_PLAYLISTS_WHY_NEW(track=track, after=after)
        elif row.kind == "removed":
            text = words.PLEX_PLAYLISTS_WHY_REMOVED(track=track, now=now)
        elif row.kind == "added":
            text = words.PLEX_PLAYLISTS_WHY_ADDED(track=track, after=after)
        elif row.kind == "moved":
            text = words.PLEX_PLAYLISTS_WHY_MOVED(track=track, now=now, after=after)
        else:
            text = words.PLEX_PLAYLISTS_WHY_KEPT(track=track)
        self.caption.setText(text)


def _label(style: str) -> QLabel:
    label = QLabel()
    label.setProperty("typeStyle", style)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


__all__ = [
    "ALL",
    "ComparisonModel",
    "OrderRow",
    "PlaylistComparison",
    "compare_orders",
    "measured_number",
    "ordering_words",
]
