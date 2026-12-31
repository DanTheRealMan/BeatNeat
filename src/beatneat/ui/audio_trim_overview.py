"""What **Trim song starts and ends** shows beside the songs themselves (0.9.10).

* :class:`TrimOverview`: how many songs were found, in three groups by how sure a cut is, with the
  way to listen to them.
* :class:`TrimResults`: the songs of a trim, what goes at each end, their length before and after,
  and what became of each.

Both show what the page (``ui/audio_trim_page.py``) gives them, and read and write nothing.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from os.path import normcase
from typing import Final

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from beatneat.db.engine import SessionFactory
from beatneat.messages import display_number
from beatneat.ui import review_messages as words
from beatneat.ui.audio_trim_detail import (
    CONFIDENCE_NAMES,
    CONFIDENCE_STATES,
    length_words,
    removed_words,
    song_name,
)
from beatneat.ui.audio_trim_work import CutBook, Finding
from beatneat.ui.design_system import StateBadge
from beatneat.ui.table_fit import TableFit, fit_table
from beatneat.ui.table_paint import TextTableModel
from beatneat.ui.table_widgets import remember_table_layout
from beatneat.ui.wrapping_row import EqualColumnsLayout

_MEANING: Final = {
    "sure": words.TRIM_SURE_NOTE,
    "likely": words.TRIM_LIKELY_NOTE,
    "check": words.TRIM_CHECK_NOTE,
}
_HEADINGS: Final = (
    words.AUDIO_TRIM_SONG,
    words.AUDIO_EDGE_START,
    words.AUDIO_EDGE_END,
    words.AUDIO_TRIM_LENGTH,
    words.TRIM_RESULT,
)
_WIDTHS: Final = (260, 180, 180, 126, 200)
_FIT: Final = TableFit(
    elastic={0: 14, 1: 9, 2: 9, 4: 12},
    compact={3: "00:00.0 → 00:00.0"},
    weights={0: 3, 1: 2, 2: 2, 4: 3},
)


def _label(name: str, style: str = "") -> QLabel:
    label = QLabel()
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    if style:
        label.setProperty("typeStyle", style)
    return label


class _Group(QFrame):
    """One group of songs: how sure a cut is, how many there are, and what that means."""

    def __init__(self, confidence: str) -> None:
        super().__init__()
        self.setObjectName("toolPageSummary")
        self._confidence = confidence
        column = QVBoxLayout(self)
        column.setContentsMargins(12, 10, 12, 10)
        column.setSpacing(4)
        head = QHBoxLayout()
        head.setSpacing(8)
        badge = StateBadge(CONFIDENCE_STATES[confidence])
        badge.setText(CONFIDENCE_NAMES[confidence]())
        badge.setAccessibleName(CONFIDENCE_NAMES[confidence]())
        head.addWidget(badge)
        head.addStretch(1)
        self.count = QLabel()
        self.count.setObjectName("toolPageHeadline")
        head.addWidget(self.count)
        column.addLayout(head)
        self.note = _label("toolPageNote")
        self.note.setText(_MEANING[confidence]())
        column.addWidget(self.note)
        column.addStretch(1)

    def show_count(self, count: int) -> None:
        self.count.setText(display_number(count))
        self.setAccessibleName(
            words.AUDIO_TRIM_FILTER_COUNT(label=CONFIDENCE_NAMES[self._confidence](), n=count)
        )


class TrimOverview(QWidget):
    """How many songs were found and what each group means, or why there are none."""

    listen_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("audioTrimOverviewPane")
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(12)
        self.found = QWidget()
        groups = EqualColumnsLayout(self.found, minimum=200)
        groups.setSpacing(8)
        self.groups = {confidence: _Group(confidence) for confidence in _MEANING}
        for group in self.groups.values():
            groups.addWidget(group)
        column.addWidget(self.found)
        self.safe = _label("audioTrimSafe", "caption")
        self.safe.setText(words.TRIM_SAFE())
        column.addWidget(self.safe)
        row = QHBoxLayout()
        self.listen_button = QPushButton(words.TRIM_START())
        self.listen_button.setObjectName("audioTrimListen")
        self.listen_button.setProperty("kind", "primary")
        self.listen_button.setProperty("actionIcon", "play")
        self.listen_button.setMinimumHeight(24)
        self.listen_button.clicked.connect(self.listen_requested)
        row.addWidget(self.listen_button)
        row.addStretch(1)
        column.addLayout(row)
        self.empty = _label("audioTrimEmpty")
        column.addWidget(self.empty)
        column.addStretch(1)
        self.show_found({}, "")

    def show_found(self, confidences: Mapping[str, int], empty: str) -> None:
        """The songs to decide in each group; ``empty``: what is said when there are none."""

        some = any(confidences.values())
        for confidence, group in self.groups.items():
            group.show_count(int(confidences.get(confidence, 0)))
        self.found.setVisible(some)
        self.listen_button.setVisible(some)
        self.empty.setText(empty)
        self.empty.setVisible(not some)


@dataclass(frozen=True, slots=True)
class TrimRow:
    """One song of a trim, as the table shows it."""

    path: str
    song: str
    start: str
    end: str
    length: str
    result: str = ""
    # Nothing became of the song yet.
    waits: bool = False
    # The file is not the original: it is trimmed, or its trim is not finished.
    changed: bool = False


def trim_row(item: Finding, cuts: CutBook, result: str | None = None) -> TrimRow:
    """``result``: why the song is left out; without one it waits for its trim."""

    return TrimRow(
        str(item["path"]),
        song_name(item),
        removed_words(item, "start", cuts.removed_seconds(item, "start")),
        removed_words(item, "end", cuts.removed_seconds(item, "end")),
        length_words(item, cuts.kept_seconds(item)),
        words.TRIM_RESULT_WAITS() if result is None else result,
        result is None,
    )


class _Rows(TextTableModel):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.rows: list[TrimRow] = []

    def replace(self, rows: Sequence[TrimRow]) -> None:
        self.beginResetModel()
        self.rows = list(rows)
        self.endResetModel()

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else len(self.rows)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else len(_HEADINGS)

    def text_for_paint(self, row: int, column: int) -> str:
        shown = self.rows[row]
        return (shown.song, shown.start, shown.end, shown.length, shown.result)[column]

    def data(
        self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.ItemDataRole.DisplayRole
    ) -> str | None:
        if not index.isValid():
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return self.text_for_paint(index.row(), index.column())
        if role == Qt.ItemDataRole.ToolTipRole:
            shown = self.rows[index.row()]
            return "\n".join(part for part in (shown.path, shown.result) if part)
        return None

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> str | None:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return _HEADINGS[section]()
        return None


class TrimResults(QWidget):
    """The songs of one trim and what became of each, with the way back to where to look."""

    overview_requested = Signal()

    def __init__(self, session_factory: SessionFactory | None) -> None:
        super().__init__()
        self.setObjectName("audioTrimResults")
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        row = QHBoxLayout()
        row.addStretch(1)
        self.overview_button = QPushButton(words.TRIM_OVERVIEW())
        self.overview_button.setObjectName("audioTrimResultsOverview")
        self.overview_button.setProperty("kind", "quiet")
        self.overview_button.setProperty("actionIcon", "none")
        self.overview_button.setMinimumHeight(24)
        self.overview_button.setToolTip(words.TRIM_OVERVIEW_TIP())
        self.overview_button.clicked.connect(self.overview_requested)
        row.addWidget(self.overview_button)
        column.addLayout(row)
        self.table = QTableView()
        self.table.setObjectName("audioTrimResultTable")
        self.table.setAccessibleName(words.TRIM_SPOKEN())
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setMinimumHeight(200)
        self._rows = _Rows(self.table)
        self.table.setModel(self._rows)
        self.table.verticalHeader().hide()
        for index, width in enumerate(_WIDTHS):
            self.table.setColumnWidth(index, width)
        fit_table(self.table, _FIT, default_widths=_WIDTHS)
        remember_table_layout(
            self.table,
            session_factory,
            "audio-trim-results",
            column_ids=tuple(heading.text for heading in _HEADINGS),
        )
        column.addWidget(self.table, 1)
        self.note = _label("audioTrimTableNote", "caption")
        self.note.setText(words.TRIM_TABLE_NOTE())
        column.addWidget(self.note)

    @property
    def rows(self) -> tuple[TrimRow, ...]:
        return tuple(self._rows.rows)

    def show_rows(self, rows: Sequence[TrimRow]) -> None:
        self._rows.replace(rows)

    def tell(
        self,
        results: Mapping[str, str],
        *,
        waiting: str | None = None,
        changed: Collection[str] = (),
    ) -> None:
        """Say what became of each song (by its path). ``waiting``: of the ones still waiting;
        ``changed``: the ones whose file is not the original now."""

        told = {normcase(path): result for path, result in results.items()}
        others = {normcase(path) for path in changed}

        def after(row: TrimRow) -> TrimRow:
            path = normcase(row.path)
            result = told.get(path, waiting if row.waits else None)
            if result is None:
                return row
            return replace(row, result=result, waits=False, changed=path in others)

        self._rows.replace([after(row) for row in self._rows.rows])


__all__ = ["TrimOverview", "TrimResults", "TrimRow", "trim_row"]
