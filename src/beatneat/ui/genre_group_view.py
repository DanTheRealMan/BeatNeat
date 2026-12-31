"""One group of the Genres page (0.9.9): its tracks in pages, and the genres of the selected one.

``GroupTracks`` lists a page of the plan's rows. ``GenrePane`` beside it says what changes and
why, and holds the genres the track gets as chips in order: move one forward or back, leave one
out, add another that the evidence names. It replaced the Choose genres window. Nothing here
writes; the page keeps the choice and its repair takes it (``genre_choices``).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import PureWindowsPath
from typing import Any, Final

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.db.engine import SessionFactory
from beatneat.domain.genre_hierarchy import HIERARCHY_SOURCE
from beatneat.domain.genre_restore import SOURCE_LABELS
from beatneat.ui import review_messages as words
from beatneat.ui.action_icons import set_action_icon
from beatneat.ui.genre_groups import GenreGroup
from beatneat.ui.genre_repair_text import (
    GENRE_JOINER,
    HIERARCHY_HOLDS,
    evidence_text,
    label_of,
)
from beatneat.ui.page_controls import PageControls
from beatneat.ui.table_fit import TableFit, fit_table
from beatneat.ui.table_widgets import remember_table_layout
from beatneat.ui.tool_inspector import WhyInspector
from beatneat.ui.tool_model import Change, Why
from beatneat.ui.wrapping_row import WrappingRowLayout

PAGE_ROWS: Final = 25
_HEADERS: Final = (
    words.TOOL_ADAPTER_FILE,
    words.GENRE_CURRENT,
    words.GENRE_PROPOSED,
    words.WHY_SOURCE,
)
# Saved table layouts use the original English IDs in every language.
COLUMNS: Final = tuple(header.text for header in _HEADERS)
_FIT: Final = TableFit(elastic={0: 14, 1: 10, 2: 14, 3: 10})


def current_text(row: Mapping[str, Any]) -> str:
    """The genres a file has now ("" for none)."""

    return GENRE_JOINER.join(str(value) for value in row.get("current_genres") or ()) or str(
        row.get("current") or ""
    )


def writes(row: Mapping[str, Any]) -> bool:
    return bool(row.get("proposed")) and not row.get("held")


def proposed_text(row: Mapping[str, Any], picked: Sequence[str] | None = None) -> str:
    """The genres a file gets, or why it stays as it is."""

    if row.get("written"):
        return words.GENRES_WRITTEN()
    held = row.get("held")
    if held == "refused":
        return words.GENRE_KEPT()
    text = GENRE_JOINER.join(str(value) for value in picked or row.get("values") or ()) or "—"
    if held == "replaced":
        return words.GENRE_LISTED(genres=text)
    if not row.get("proposed"):
        return words.GENRE_SOURCE_NONE()
    if picked is not None:
        return words.GENRE_CHOICE(genres=text)
    if row.get("choices"):
        return words.GENRE_POSSIBLE(genres=text, n=len(row["choices"]))
    return text


def source_text(row: Mapping[str, Any]) -> str:
    source = str(row.get("source"))
    return label_of(source, HIERARCHY_SOURCE if source in HIERARCHY_SOURCE else SOURCE_LABELS)


def reason_text(row: Mapping[str, Any]) -> str:
    """Why this change, or what holds the track."""

    hold = HIERARCHY_HOLDS.get(str(row.get("held")))
    return " ".join(part for part in (hold() if hold else "", evidence_text(row)) if part)


class GroupTracks(QWidget):
    """A group's name, one page of its tracks and the page controls."""

    back_requested = Signal()
    page_requested = Signal(int, int)  # the page and how many tracks it holds
    row_selected = Signal(object)
    included = Signal(object, bool)

    def __init__(self, session_factory: SessionFactory | None) -> None:
        super().__init__()
        self.setObjectName("genreGroupTracks")
        self.rows: tuple[Mapping[str, Any], ...] = ()
        self.page_size = PAGE_ROWS
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(10)
        self.back_button = QPushButton(words.GENRES_BACK())
        self.back_button.setObjectName("genreGroupsBack")
        self.back_button.setProperty("kind", "quiet")
        self.back_button.setProperty("actionIcon", "back")
        set_action_icon(self.back_button, "back", size=14)
        self.back_button.clicked.connect(self.back_requested)
        head.addWidget(self.back_button)
        self.title_label = QLabel()
        self.title_label.setObjectName("toolPageHeadline")
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        self.title_label.setWordWrap(True)
        head.addWidget(self.title_label, 1)
        column.addLayout(head)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setObjectName("genresPlanTable")
        self.table.setAccessibleName(words.GENRES_TRACKS_NAME())
        self.table.setHorizontalHeaderLabels([header() for header in _HEADERS])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setTabKeyNavigation(False)
        self.table.verticalHeader().setVisible(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        fit_table(self.table, _FIT, default_widths=(230, 160, 220, 150))
        remember_table_layout(self.table, session_factory, "genre-group-tracks", column_ids=COLUMNS)
        self.table.itemSelectionChanged.connect(self._selected)
        self.table.itemChanged.connect(self._inclusion_changed)
        column.addWidget(self.table, 1)
        self.pager = PageControls()
        self.pager.page_requested.connect(
            lambda page: self.page_requested.emit(page, self.page_size)
        )
        self.pager.page_size_changed.connect(self._resize_pages)
        column.addWidget(self.pager)

    def _resize_pages(self, size: int) -> None:
        self.page_size = size
        self.page_requested.emit(0, size)

    def show_group(self, group: GenreGroup) -> None:
        """Name the group; its first page is on its way."""

        self.title_label.setText(words.GENRES_GROUP_TITLE(group=group.name, n=group.files))
        self.rows = ()
        self.table.setRowCount(0)
        self.pager.set_state(0, self.page_size, group.files)

    def show_page(
        self,
        rows: Sequence[Mapping[str, Any]],
        page: int,
        total: int,
        picks: Mapping[str, Sequence[str]],
    ) -> None:
        with QSignalBlocker(self.table):
            self.rows = tuple(rows)
            self.table.setRowCount(len(self.rows))
            for index in range(len(self.rows)):
                self._fill(index, picks)
            self.table.clearSelection()
            self.table.setCurrentCell(-1, -1)
        self.pager.set_state(page, self.page_size, total)
        self.table.scrollToTop()
        if self.rows:
            self.table.selectRow(0)
        else:
            self.row_selected.emit(None)

    def offer_ticks(self, enabled: bool, omitted: set[str]) -> None:
        with QSignalBlocker(self.table):
            for index, row in enumerate(self.rows):
                item = self.table.item(index, 0)
                if item is None:
                    continue
                if not enabled or not writes(row):
                    item.setData(Qt.ItemDataRole.CheckStateRole, None)
                    continue
                skip = str(row.get("record_id")) in omitted
                item.setCheckState(Qt.CheckState.Unchecked if skip else Qt.CheckState.Checked)

    def _inclusion_changed(self, item: QTableWidgetItem) -> None:
        if item.column() == 0 and item.data(Qt.ItemDataRole.CheckStateRole) is not None:
            self.included.emit(self.rows[item.row()], item.checkState() == Qt.CheckState.Checked)

    def update_row(self, record: str, picks: Mapping[str, Sequence[str]]) -> None:
        """Show another choice of genres in its row; the list stays where it is."""

        for index, row in enumerate(self.rows):
            if str(row.get("record_id")) == record:
                self._fill(index, picks)

    def _fill(self, index: int, picks: Mapping[str, Sequence[str]]) -> None:
        row = self.rows[index]
        path = str(row.get("path") or "")
        texts = (
            PureWindowsPath(path).name,
            current_text(row) or words.GENRE_REASON_MISSING(),
            proposed_text(row, picks.get(str(row.get("record_id")))),
            source_text(row),
        )
        for column, text in enumerate(texts):
            item = self.table.item(index, column)
            if item is None:
                item = QTableWidgetItem()
                self.table.setItem(index, column, item)
            item.setText(text)
            item.setToolTip(path if column == 0 else text)

    def selected(self) -> Mapping[str, Any] | None:
        index = self.table.currentRow()
        chosen = self.table.selectionModel().hasSelection()
        return self.rows[index] if chosen and 0 <= index < len(self.rows) else None

    def _selected(self) -> None:
        self.row_selected.emit(self.selected())


class GenreOrder(QFrame):
    """The genres a track gets, in order, and the others it could get."""

    changed = Signal(list)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("toolPageWhy")
        column = QVBoxLayout(self)
        column.setContentsMargins(12, 10, 12, 12)
        column.setSpacing(6)
        heading = QLabel(words.GENRES_PICK())
        heading.setObjectName("toolPageWhyHeading")
        column.addWidget(heading)
        self._chips = QWidget()
        self._chips.setObjectName("toolPageChips")
        self._chips.setAccessibleName(words.GENRES_PICK())
        self._row = WrappingRowLayout(self._chips)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(6)
        column.addWidget(self._chips)
        self.note_label = QLabel()
        self.note_label.setObjectName("toolPageScopeNote")
        self.note_label.setWordWrap(True)
        column.addWidget(self.note_label)
        line = WrappingRowLayout()
        line.setSpacing(8)
        self.add_button = QPushButton(words.GENRES_ADD())
        self.add_button.setObjectName("genresAddButton")
        self.add_button.setToolTip(words.GENRES_ADD_TIP())
        self.add_button.setProperty("actionIcon", "none")
        self.add_menu = QMenu(self.add_button)
        self.add_button.setMenu(self.add_menu)
        line.addWidget(self.add_button)
        self.reset_button = QPushButton(words.GENRES_RESET())
        self.reset_button.setObjectName("genresResetButton")
        self.reset_button.setProperty("kind", "quiet")
        self.reset_button.setProperty("actionIcon", "none")
        self.reset_button.clicked.connect(lambda: self.changed.emit([]))
        line.addWidget(self.reset_button)
        column.addLayout(line)
        self.genres: list[str] = []
        self._drawn: list[QWidget] = []
        self._single = False
        self.buttons: dict[tuple[str, str], QToolButton] = {}
        self.hide()

    def show_genres(
        self, chosen: Sequence[str], offered: Sequence[str], *, single: bool, picked: bool
    ) -> None:
        """``chosen`` in order; ``offered`` are the others the evidence names."""

        focus = self._focused()
        self.genres = list(chosen)
        self._single = single
        for chip in self._drawn:
            self._row.removeWidget(chip)
            chip.hide()
            chip.setParent(None)
            chip.deleteLater()
        self.buttons = {}
        self._drawn = [self._chip(place, genre) for place, genre in enumerate(self.genres)]
        for chip in self._drawn:
            self._row.addWidget(chip)
        self.add_menu.clear()
        for genre in offered:
            action = self.add_menu.addAction(genre.replace("&", "&&"))
            action.triggered.connect(lambda _checked=False, name=genre: self._add(name))
        self.add_button.setText(words.GENRES_OTHER() if single else words.GENRES_ADD())
        self.add_button.setVisible(bool(offered))
        self.reset_button.setVisible(picked)
        self.note_label.setText(
            words.GENRES_PICK_YOURS()
            if picked
            else words.GENRES_PICK_ONE()
            if single
            else words.GENRES_PICK_MANY()
        )
        self._focus(focus)

    def _chip(self, place: int, genre: str) -> QWidget:
        chip = QWidget()
        chip.setObjectName("toolPageTouches")  # only holds its parts, on the pane's ground
        row = QHBoxLayout(chip)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(2)
        name = QLabel(words.GENRES_CHIP(place=place + 1, genre=genre))
        name.setObjectName("toolPageTouch")  # the look of a chip in the header
        name.setTextFormat(Qt.TextFormat.PlainText)
        row.addWidget(name)
        last = len(self.genres) - 1
        for key, sign, tip, shown in (
            ("earlier", "←", words.GENRES_EARLIER, place > 0),
            ("later", "→", words.GENRES_LATER, place < last),
            ("remove", "\N{MULTIPLICATION SIGN}", words.GENRES_REMOVE, last > 0),
        ):
            if not shown:
                continue
            button = QToolButton()
            button.setObjectName(f"genreChip{key.title()}")
            button.setText(sign)
            button.setAutoRaise(True)
            button.setFixedSize(24, 24)
            button.setProperty("actionIcon", "none")
            button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            button.setToolTip(tip(genre=genre))
            button.setAccessibleName(tip(genre=genre))
            button.clicked.connect(
                lambda _checked=False, key=key, genre=genre: self._press(key, genre)
            )
            self.buttons[(genre, key)] = button
            row.addWidget(button)
        return chip

    def _press(self, key: str, genre: str) -> None:
        genres = list(self.genres)
        place = genres.index(genre)
        genres.pop(place)
        if key != "remove":
            genres.insert(place + (-1 if key == "earlier" else 1), genre)
        self.changed.emit(genres)

    def _add(self, genre: str) -> None:
        self.changed.emit([genre] if self._single else [*self.genres, genre])

    def _focused(self) -> tuple[str, str] | None:
        focus = self.window().focusWidget()
        return next((key for key, button in self.buttons.items() if button is focus), None)

    def _focus(self, last: tuple[str, str] | None) -> None:
        """The chips were drawn again: the focus goes on with the genre that was moved."""

        if last is None:
            return
        genre, key = last
        other = {"earlier": "later", "later": "earlier"}.get(key, "")
        button = self.buttons.get((genre, key)) or self.buttons.get((genre, other))
        target = button or next(iter(self.buttons.values()), None) or self.reset_button
        target.setFocus(Qt.FocusReason.OtherFocusReason)


class GenrePane(QWidget):
    """The selected track: its genres now and after, why, and the genres to choose from."""

    picked = Signal(str, list)  # the record and the genres ([]: what the check found)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("genrePane")
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        self.why = WhyInspector()
        column.addWidget(self.why, 1)
        self.order = GenreOrder()
        self.order.changed.connect(self._changed)
        column.addWidget(self.order)
        self._record = ""

    def show_row(
        self, row: Mapping[str, Any] | None, picks: Mapping[str, Sequence[str]], *, single: bool
    ) -> None:
        """``single``: Genres per track is One genre."""

        if row is None:
            self._record = ""
            self.why.show_why(None)
            self.order.hide()
            return
        self._record = str(row.get("record_id"))
        pick = picks.get(self._record)
        values = [str(value) for value in row.get("values") or ()]
        chosen = list(pick or values)
        path = str(row.get("path") or "")
        changes: tuple[tuple[str, Change], ...] = ()
        if writes(row):
            change = Change(current_text(row), GENRE_JOINER.join(chosen))
            changes = ((words.FIELD_GENRE(), change),)
        evidence = row.get("evidence") or {}
        kept = str(evidence.get("path") or evidence.get("backup") or "")
        self.why.show_why(
            Why(
                PureWindowsPath(path).name,
                path=path,
                changes=changes,
                text=current_text(row)
                if row.get("written")
                else reason_text(row)
                if writes(row)
                else self._left_alone(row),
                facts=((words.WHY_SOURCE(), source_text(row)),) if writes(row) else (),
                technical=((words.WHY_SOURCE(), kept),) if kept else (),
            )
        )
        choices = [str(value) for value in row.get("choices") or ()]
        offered = [name for name in dict.fromkeys([*values, *choices]) if name not in chosen]
        # Genre order keeps every genre in the audited order.
        choosable = writes(row) and str(row.get("reason")) != "hierarchy"
        self.order.setVisible(choosable and (len(chosen) > 1 or bool(offered)))
        self.order.show_genres(chosen, offered, single=single, picked=pick is not None)

    @staticmethod
    def _left_alone(row: Mapping[str, Any]) -> str:
        reason = reason_text(row)
        if not row.get("held") and not reason:
            return words.GENRES_NOWHERE()
        return f"{proposed_text(row)}. {reason}" if reason else proposed_text(row)

    def _changed(self, genres: list[str]) -> None:
        if self._record:
            self.picked.emit(self._record, genres)


__all__ = [
    "COLUMNS",
    "PAGE_ROWS",
    "GenreOrder",
    "GenrePane",
    "GroupTracks",
    "current_text",
    "proposed_text",
    "source_text",
]
