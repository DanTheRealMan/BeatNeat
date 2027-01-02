"""One album in one file as it would be split: what the person sees and can change (0.9.13).

``open_album`` starts with a file, ``show_preview`` shows what the service proposes for it, and
``request`` is what the person chose since. ``changed`` says that this is no longer what is shown.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import PureWindowsPath
from typing import Any, Final

from PySide6.QtCore import QDir, QSignalBlocker, Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.messages import display_number
from beatneat.ui import messages_tools_split as words
from beatneat.ui.charts import format_bytes, format_duration
from beatneat.ui.split_album_calls import Document
from beatneat.ui.split_album_words import ALBUM_FIELDS, letters_name, split_reason
from beatneat.ui.table_fit import TableFit, fit_table
from beatneat.ui.wrapping_check_box import WrappingCheckBox

_NUMBER, _TITLE, _ARTIST, _LENGTH, _FILE, _NOTE = range(6)
# The columns the person can type in, by the names of a request.
_TYPED: Final[Mapping[int, str]] = {_TITLE: "title", _ARTIST: "artist", _FILE: "file_name"}
_WIDTHS: Final = (44, 210, 160, 64, 230, 200)
_FIT: Final = TableFit(
    elastic={_TITLE: 10, _ARTIST: 8, _FILE: 10, _NOTE: 8},
    weights={_TITLE: 210, _ARTIST: 160, _FILE: 230, _NOTE: 200},
)
_MOST_VISIBLE_SONGS: Final = 14
_MOST_CHARACTERS: Final = 1_000


def fit_rows(table: QTableView, rows: int, most: int) -> None:
    """As high as its rows, up to ``most`` of them."""

    height = (
        table.horizontalHeader().sizeHint().height()
        + min(max(1, rows), most) * table.verticalHeader().defaultSectionSize()
        + 2 * table.frameWidth()
        + 4
    )
    if (table.minimumHeight(), table.maximumHeight()) != (height, height):
        table.setFixedHeight(height)


class _SongTable(QTableWidget):
    """The songs. A cell that is being typed in keeps its text when a new preview arrives."""

    def __init__(self) -> None:
        super().__init__(0, len(_WIDTHS))
        self.setObjectName("splitAlbumSongs")
        self.setAccessibleName(words.SPLIT_SONG_TABLE())
        self.setHorizontalHeaderLabels(
            [
                words.SPLIT_NUMBER(),
                words.SPLIT_SONG_TITLE(),
                words.SPLIT_SONG_ARTIST(),
                words.SPLIT_SONG_LENGTH(),
                words.SPLIT_SONG_FILE(),
                words.SPLIT_STATE(),
            ]
        )
        self.setToolTip(words.SPLIT_EDIT_TIP())
        self.setAlternatingRowColors(True)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setTabKeyNavigation(False)  # Tab leaves the list; the arrow keys go through it
        self.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
            | QAbstractItemView.EditTrigger.AnyKeyPressed
        )
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(max(28, self.fontMetrics().height() + 12))
        for column, width in enumerate(_WIDTHS):
            self.setColumnWidth(column, width)
        fit_table(self, _FIT, default_widths=_WIDTHS)

    def is_typed_in(self, row: int, column: int) -> bool:
        return (
            self.state() == QAbstractItemView.State.EditingState
            and self.currentRow() == row
            and self.currentColumn() == column
        )

    def set_text(self, row: int, column: int, text: str, tip: str = "") -> None:
        item = self.item(row, column)
        if item is None:
            item = QTableWidgetItem()
            if column not in _TYPED:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            if column in {_NUMBER, _LENGTH}:
                item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.setItem(row, column, item)
        if not self.is_typed_in(row, column):
            item.setText(text)
        item.setToolTip(tip or text)

    def fit_height(self) -> None:
        """All songs of a usual album without a scroll bar of its own."""

        fit_rows(self, self.rowCount(), _MOST_VISIBLE_SONGS)


class SplitAlbumEditor(QWidget):
    """The album that is open. It asks nothing itself."""

    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("splitAlbumEditor")
        self.path = ""
        self.document: Document = {}
        self._sheet: str | None = None
        self._encoding: str | None = None
        self._folder: str | None = None
        self._album: dict[str, str] = {}
        self._songs: dict[int, dict[str, str]] = {}

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        self.name_label = _label("toolPageHeadline")
        column.addWidget(self.name_label)
        self.facts_label = _label("toolPageNote")
        column.addWidget(self.facts_label)
        self.reason_label = _label("toolPageStale")
        column.addWidget(self.reason_label)

        self.fields = QWidget()
        grid = QGridLayout(self.fields)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        self.sheet_box = self._choice(grid, 0, 0, "splitAlbumSheet", words.SPLIT_SHEET())
        self.sheet_box.activated.connect(self._sheet_chosen)
        self.letters_box = self._choice(grid, 0, 2, "splitAlbumLetters", words.SPLIT_LETTERS())
        self.letters_box.activated.connect(self._letters_chosen)
        self.edits: dict[str, QLineEdit] = {}
        for place, (name, value) in enumerate(ALBUM_FIELDS.items()):
            edit = QLineEdit()
            edit.setMaxLength(32 if name == "date" else _MOST_CHARACTERS)
            edit.textEdited.connect(lambda text, name=name: self._album_typed(name, text))
            _named(grid, 1 + place // 2, 2 * (place % 2), edit, f"splitAlbum_{name}", value())
            self.edits[name] = edit
        self.folder_edit = QLineEdit()
        self.folder_edit.setReadOnly(True)
        self.folder_button = QPushButton(words.SPLIT_BROWSE())
        self.folder_button.setObjectName("splitAlbumFolderBrowse")
        self.folder_button.setAccessibleName(words.SPLIT_FOLDER_CHOOSE())
        self.folder_button.setProperty("actionIcon", "none")
        self.folder_button.clicked.connect(self._choose_folder)
        line = QHBoxLayout()
        line.setSpacing(8)
        label = _named(grid, 3, 0, None, "splitAlbumFolder", words.SPLIT_TO())
        self.folder_edit.setObjectName("splitAlbumFolder")
        self.folder_edit.setAccessibleName(words.SPLIT_TO())
        label.setBuddy(self.folder_edit)
        line.addWidget(self.folder_edit, 1)
        line.addWidget(self.folder_button)
        grid.addLayout(line, 3, 1, 1, 3)
        column.addWidget(self.fields)

        self.intro_label = _label("toolPageNote")
        self.intro_box = QComboBox()
        self.intro_box.setObjectName("splitAlbumIntro")
        self.intro_box.addItem(words.SPLIT_KEEP_INTRO(), False)
        self.intro_box.addItem(words.SPLIT_SEPARATE_INTRO(), True)
        self.intro_box.activated.connect(self._intro_chosen)
        self.intro_label.setBuddy(self.intro_box)
        column.addWidget(self.intro_label)
        column.addWidget(self.intro_box)
        self.notes_label = _label("toolPageNote")
        column.addWidget(self.notes_label)
        self.table = _SongTable()
        self.table.itemChanged.connect(self._song_typed)
        # A cell that was left without a change shows what the last preview said.
        self.table.itemDelegate().closeEditor.connect(
            lambda *_: QTimer.singleShot(0, self, self._show_songs)
        )
        column.addWidget(self.table)
        self.space_label = _label("toolPageNote")
        column.addWidget(self.space_label)
        self.move_box = WrappingCheckBox(words.SPLIT_MOVE())
        self.move_box.setObjectName("splitAlbumMove")
        self.move_box.clicked.connect(lambda _checked=False: self.changed.emit())
        column.addWidget(self.move_box)
        self.move_note = _label("toolPageNote")
        column.addWidget(self.move_note)

    @staticmethod
    def _choice(grid: QGridLayout, row: int, column: int, name: str, label: str) -> QComboBox:
        box = QComboBox()
        box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        box.setMinimumContentsLength(14)
        _named(grid, row, column, box, name, label)
        return box

    # What is open --------------------------------------------------------------------------------

    def open_album(self, path: str) -> None:
        """Start with this file and nothing chosen."""

        self.path = path
        self.document = {}
        self._sheet = self._encoding = self._folder = None
        self._album, self._songs = {}, {}
        self.intro_box.setCurrentIndex(0)
        self.move_box.setChecked(False)
        for edit in self.edits.values():
            edit.clear()
        self.show_preview({"path": path})

    def request(self) -> Document:
        """What to look at, with everything the person chose."""

        return {
            "path": self.path,
            **({} if self._sheet is None else {"sheet": self._sheet}),
            **({} if self._encoding is None else {"encoding": self._encoding}),
            **({} if self._folder is None else {"folder": self._folder}),
            "album": dict(self._album),
            "songs": [{"number": number, **typed} for number, typed in sorted(self._songs.items())],
            "move_original": self.move_box.isChecked(),
            "separate_intro": bool(self.intro_box.currentData()),
        }

    def set_reason(self, reason: str) -> None:
        """Why this can't be split; "" when it can."""

        self.reason_label.setText(reason)
        self.reason_label.setVisible(bool(reason))

    def show_preview(self, document: Mapping[str, Any]) -> None:
        self.document = dict(document)
        self.name_label.setText(PureWindowsPath(self.path).name)
        self.name_label.setToolTip(self.path)
        self.name_label.show()
        self.facts_label.setText(_facts(document))
        self.facts_label.setVisible(bool(self.facts_label.text()))
        self.set_reason(split_reason(str(document.get("reason") or "")))
        self._show_choices()
        songs = bool(document.get("songs"))
        album = document.get("album") or {}
        for name, edit in self.edits.items():
            if not edit.hasFocus() and name not in self._album:
                edit.setText(str(album.get(name) or ""))
        self.folder_edit.setText(str(document.get("folder") or ""))
        self.folder_edit.setCursorPosition(0)
        self.fields.setVisible(bool(document.get("sheets")))
        for widget in (*self.edits.values(), self.folder_edit, self.folder_button):
            widget.setEnabled(songs)
        intro = float(document.get("intro_seconds") or 0)
        self.intro_label.setVisible(intro > 0)
        self.intro_box.setVisible(intro > 0)
        if intro > 0:
            duration = (
                format_duration(intro)
                if intro.is_integer()
                else f"{int(intro) // 60}:{int(intro) % 60:02d}."
                f"{max(1, int(intro * 1000) % 1000):03d}".rstrip("0")
            )
            self.intro_label.setText(words.SPLIT_INTRO(duration=duration))
            self.intro_box.setAccessibleName(self.intro_label.text())
            self.intro_box.setCurrentIndex(int(bool(document.get("separate_intro"))))
        notes = _notes(document)
        self.notes_label.setText("\n".join(notes))
        self.notes_label.setVisible(bool(notes))
        self._show_songs()
        self.table.setVisible(songs)
        self.space_label.setText(_space(document))
        self.space_label.setVisible(bool(self.space_label.text()))
        self._show_move(document.get("move_original") or {}, songs)

    def _show_choices(self) -> None:
        with QSignalBlocker(self.sheet_box), QSignalBlocker(self.letters_box):
            self.sheet_box.clear()
            taken = (self.document.get("sheet") or {}).get("key")
            for sheet in self.document.get("sheets") or ():
                self.sheet_box.addItem(_sheet_name(sheet), sheet["key"])
                if sheet["key"] == taken:
                    self.sheet_box.setCurrentIndex(self.sheet_box.count() - 1)
            self.sheet_box.setEnabled(self.sheet_box.count() > 1)
            self.letters_box.clear()
            encoding = self.document.get("encoding") or {}
            read = letters_name(str(encoding["name"])) if encoding else ""
            if self._encoding is None:
                self.letters_box.addItem(words.SPLIT_LETTERS_AUTO(name=read) if read else "", None)
            else:
                self.letters_box.addItem(words.SPLIT_LETTERS_LET(), None)
            for name in self.document.get("encodings") or ():
                self.letters_box.addItem(letters_name(name), name)
                if name == self._encoding:
                    self.letters_box.setCurrentIndex(self.letters_box.count() - 1)
            # A table inside the file holds no text.
            table = (self.document.get("sheet") or {}).get("kind") == "table_inside"
            self.letters_box.setEnabled(bool(self.document.get("sheets")) and not table)

    @Slot()
    def _show_songs(self) -> None:
        songs = self.document.get("songs") or []
        table = self.table
        with QSignalBlocker(table):
            table.setRowCount(len(songs))
            for row, song in enumerate(songs):
                number = str(song["number"])
                table.set_text(row, _NUMBER, number)
                table.set_text(row, _TITLE, str(song["title"]))
                table.set_text(row, _ARTIST, str(song["artist"] or ""))
                table.set_text(row, _LENGTH, format_duration(song["seconds"]))
                table.set_text(row, _FILE, str(song["file_name"]), str(song["target"]))
                table.set_text(row, _NOTE, _song_note(song))
        table.fit_height()

    def _show_move(self, move: Mapping[str, Any], songs: bool) -> None:
        possible = bool(move.get("possible"))
        with QSignalBlocker(self.move_box):
            # What the service will do is what the tick says.
            self.move_box.setChecked(bool(move.get("chosen")))
        self.move_box.setEnabled(possible)
        self.move_box.setVisible(songs)
        reason = split_reason(str(move.get("reason") or ""))
        self.move_note.setText(reason or words.SPLIT_MOVE_NOTE())
        self.move_note.setVisible(songs)

    # What the person chooses ---------------------------------------------------------------------

    def _sheet_chosen(self, index: int) -> None:
        key = self.sheet_box.itemData(index)
        if key == (self.document.get("sheet") or {}).get("key"):
            return
        # Another sheet has other songs: what was typed belongs to the first one.
        self._sheet, self._encoding = str(key), None
        self._album, self._songs = {}, {}
        self.intro_box.setCurrentIndex(0)
        self.changed.emit()

    def _intro_chosen(self, index: int) -> None:
        if not self.intro_box.itemData(index):
            self._songs.pop(0, None)
        self.changed.emit()

    def _letters_chosen(self, index: int) -> None:
        encoding = self.letters_box.itemData(index)
        if encoding != self._encoding:
            self._encoding = encoding
            self.changed.emit()

    def _album_typed(self, name: str, text: str) -> None:
        self._album[name] = text
        self.changed.emit()

    def _song_typed(self, item: QTableWidgetItem) -> None:
        name = _TYPED.get(item.column())
        songs = self.document.get("songs") or []
        if name is None or not 0 <= item.row() < len(songs):
            return
        number = int(songs[item.row()]["number"])
        typed = self._songs.setdefault(number, {})
        text = item.text().strip()
        if text or name == "artist":
            typed[name] = text
        else:
            # Without a title or a file name of their own, the proposal counts again.
            typed.pop(name, None)
        self.changed.emit()

    def _choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, words.SPLIT_FOLDER_CHOOSE(), self.folder_edit.text()
        )
        if folder:
            self._folder = QDir.toNativeSeparators(folder)
            self.changed.emit()


def _facts(document: Mapping[str, Any]) -> str:
    if not document.get("sample_rate"):
        return ""
    rate = float(document["sample_rate"]) / 1000
    return words.SPLIT_FACTS(
        length=format_duration(document["seconds"]),
        rate=display_number(rate, decimals=0 if rate.is_integer() else 1),
        bits=int(document["bits_per_sample"]),
        size=format_bytes(document["size_bytes"]),
    )


def _sheet_name(sheet: Mapping[str, Any]) -> str:
    if sheet["kind"] == "text_inside":
        return words.SPLIT_SHEET_TEXT()
    if sheet["kind"] == "table_inside":
        return words.SPLIT_SHEET_TABLE()
    return str(sheet["name"])


def _notes(document: Mapping[str, Any]) -> list[str]:
    """What the person should know of the album before the split."""

    notes = []
    encoding = document.get("encoding")
    if encoding and not encoding["sure"]:
        notes.append(words.SPLIT_LETTERS_UNSURE())
    if document.get("gaps"):
        notes.append(words.SPLIT_GAPS())
    if named := document.get("named_in_sheet"):
        notes.append(words.SPLIT_NAMED(name=str(named)))
    for found in document.get("differences") or ():
        notes.append(
            words.SPLIT_DIFFERS(
                field=ALBUM_FIELDS[found["value"]](),
                here=str(found["in_file"]),
                there=str(found["in_sheet"]),
            )
        )
    if document.get("split_run_id"):
        notes.append(words.SPLIT_WAS_NOTE())
    return notes


def _space(document: Mapping[str, Any]) -> str:
    if not document.get("songs"):
        return ""
    free = document.get("free_bytes")
    lines = [words.SPLIT_COVER() if document.get("cover") else words.SPLIT_NO_COVER()]
    if left := document.get("left_behind"):
        lines.append(words.SPLIT_LEFT_BEHIND(names=", ".join(left)))
    lines.append(
        words.SPLIT_SPACE(
            new=format_bytes(document["new_bytes"]),
            free="?" if free is None else format_bytes(free),
        )
    )
    return "\n".join(lines)


def _song_note(song: Mapping[str, Any]) -> str:
    said = []
    if song.get("problem"):
        said.append(split_reason(str(song["problem"])))
    if note := song.get("note"):
        said.append(split_reason(str(note)))
    if song.get("title_proposed"):
        said.append(words.SPLIT_NO_TITLE())
    if song.get("after_pause"):
        said.append(words.SPLIT_AFTER_PAUSE())
    return " ".join(said)


def _label(name: str) -> QLabel:
    label = QLabel()
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.hide()
    return label


def _named(
    grid: QGridLayout, row: int, column: int, field: QWidget | None, name: str, text: str
) -> QLabel:
    label = QLabel(text)
    grid.addWidget(label, row, column)
    if field is not None:
        field.setObjectName(name)
        field.setAccessibleName(text)
        label.setBuddy(field)
        grid.addWidget(field, row, column + 1)
    return label


__all__ = ["SplitAlbumEditor", "fit_rows"]
