"""Parts of the Plex playlists page: the order, where the playlist goes, and its warning (0.9.9)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Final

from PySide6.QtCore import (
    QModelIndex,
    QPersistentModelIndex,
    QSize,
    QSortFilterProxyModel,
    Qt,
    Signal,
)
from PySide6.QtGui import QResizeEvent, QStandardItemModel
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.domain.playlist_recipe_fields import PLAYLIST_FIELD_LABELS
from beatneat.ui import messages_tools_plex as menus
from beatneat.ui import review_messages as words
from beatneat.ui.action_icons import set_action_icon
from beatneat.ui.local_choices import ChoiceCompleter, Listed, folded, rank
from beatneat.ui.notices import show_notice
from beatneat.ui.playlist_rule_rows import field_label
from beatneat.ui.setting_info import INFO_BUTTON_SIZE

type Document = dict[str, Any]

LISTED: Final = "as_listed"
RANDOM: Final = "random"
BY_KEY: Final = "key_and_energy"
BY_FIELD: Final = "field"
TO_NEW: Final = "new"
TO_EXISTING: Final = "existing"
TO_FILE: Final = "file"


def note(text: str = "") -> QLabel:
    label = QLabel(text)
    label.setObjectName("toolPageScopeNote")
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def heading(text: str) -> QLabel:
    label = QLabel(text)
    label.setProperty("typeStyle", "bodyStrong")
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def shrinking(combo: QComboBox) -> QComboBox:
    """Let a list with long names be narrower than its longest one."""

    combo.setMinimumContentsLength(9)
    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    combo.setMaxVisibleItems(16)
    return combo


# A menu row's name without its number, count and marks.
NAME_ROLE: Final = Qt.ItemDataRole.UserRole + 72


def _row_names(index: QModelIndex | QPersistentModelIndex) -> tuple[str, ...]:
    names = (index.data(NAME_ROLE), index.data())
    return tuple(str(name) for name in names if name)


class _Found(QSortFilterProxyModel):
    """The menu's rows for the typed text, the best first. Equal ones keep the menu's order."""

    typed = ""

    def look_for(self, text: str) -> None:
        self.typed = text.strip()
        self.invalidate()

    def filterAcceptsRow(self, row: int, parent: QModelIndex | QPersistentModelIndex) -> bool:
        names = _row_names(self.sourceModel().index(row, 0, parent))
        return folded(self.typed) in folded(" · ".join(names))

    def lessThan(
        self, left: QModelIndex | QPersistentModelIndex, right: QModelIndex | QPersistentModelIndex
    ) -> bool:
        first, second = (
            (rank(self.typed, _row_names(index)), index.row()) for index in (left, right)
        )
        return first < second


class _Matches(ChoiceCompleter):
    """The rows of a menu. Only a row of it counts, never the typed text by itself."""

    def __init__(self, edit: QLineEdit, combo: QComboBox) -> None:
        super().__init__(edit, self._listed)
        self.combo = combo
        self.found = _Found(self)
        self.found.setSourceModel(combo.model())
        self.found.sort(0)
        self.setModel(self.found)
        edit.textEdited.connect(self._typing)

    def _typing(self, text: str) -> None:
        self.found.look_for(text)
        self._mark.start()

    def _listed(self) -> list[Listed]:
        rows = (self.found.index(row, 0) for row in range(self.found.rowCount()))
        return [(_row_names(row), str(row.data(Qt.ItemDataRole.UserRole))) for row in rows]

    def commit_row(self, index: QModelIndex) -> None:
        combo = self.combo
        # Labels can coincide, even after adding a playlist number. Match the
        # stored choice itself and reject disabled or stale results.
        if not index.isValid() or not index.flags() & Qt.ItemFlag.ItemIsEnabled:
            return
        row = combo.findData(index.data(Qt.ItemDataRole.UserRole))
        if row < 0 or combo.itemText(row) != index.data():
            return
        combo.setCurrentIndex(row)
        combo.setEditText(combo.itemText(row))
        combo.activated.emit(row)


def searchable(combo: QComboBox) -> QComboBox:
    """Type to filter. A partial name is never an identity."""
    combo.setEditable(True)
    combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
    combo.setDuplicatesEnabled(False)
    edit = combo.lineEdit()
    if edit is not None:
        completer = _Matches(edit, combo)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        combo.setCompleter(completer)
        edit.installEventFilter(completer)
    return combo


class WarningRow(QWidget):
    """0.9.7: a warning with its button beside it, or under the text when the row is too
    narrow for both, so the button stays on screen in a narrow window. The row never asks for
    more width than the button and a short line of text."""

    _TEXT_MIN = 160
    _TEXT_BESIDE = 280

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("plexPlaylistWarning")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(10, 6, 10, 6)
        self._grid.setColumnStretch(1, 1)
        self.icon = QLabel()
        self.icon.setAccessibleName(words.RECIPE_EDITOR_WARNING())
        self.text = QLabel()
        self.text.setAccessibleName(words.RECIPE_EDITOR_READ_NOTE())
        self.text.setTextFormat(Qt.TextFormat.PlainText)
        self.text.setWordWrap(True)
        self.button = QPushButton(words.RECIPE_EDITOR_READ_BUTTON())
        self.button.setAutoDefault(False)
        self.button.setProperty("actionIcon", "none")
        self._beside: bool | None = None
        self._grid.addWidget(self.icon, 0, 0, Qt.AlignmentFlag.AlignTop)
        self._grid.addWidget(self.text, 0, 1)
        self._place(beside=True)

    @property
    def button_beside(self) -> bool:
        return bool(self._beside)

    def _fixed_width(self) -> int:
        margins = self._grid.contentsMargins()
        spacing = max(0, self._grid.horizontalSpacing())
        return margins.left() + margins.right() + self.icon.sizeHint().width() + spacing

    def _place(self, *, beside: bool) -> None:
        if beside == self._beside:
            return
        self._beside = beside
        self._grid.removeWidget(self.button)
        if beside:
            self._grid.addWidget(self.button, 0, 2, Qt.AlignmentFlag.AlignVCenter)
        else:
            self._grid.addWidget(self.button, 1, 1, Qt.AlignmentFlag.AlignLeft)
        self.updateGeometry()

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint()
        button = self.button.sizeHint().width()
        return QSize(self._fixed_width() + max(self._TEXT_MIN, button), hint.height())

    def resizeEvent(self, event: QResizeEvent) -> None:
        spacing = max(0, self._grid.horizontalSpacing())
        needed = self._fixed_width() + self._TEXT_BESIDE + spacing + self.button.sizeHint().width()
        self._place(beside=event.size().width() >= needed)
        super().resizeEvent(event)


class PlaylistOrder(QWidget):
    """As listed, at random, by key and energy, or by one field, up or down."""

    changed = Signal()
    # Randomize was chosen: the page draws a new order.
    shuffled = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        line = QHBoxLayout()
        self.order = shrinking(QComboBox())
        self.order.setObjectName("newPlaylistOrder")
        self.order.setAccessibleName(words.RECIPE_EDITOR_ORDER())
        self._model = QStandardItemModel(self.order)
        self.order.setModel(self._model)
        for name, value in (
            (words.RECIPE_EDITOR_LISTED, LISTED),
            (words.RECIPE_EDITOR_RANDOM, RANDOM),
            (words.RECIPE_EDITOR_KEY_ORDER, BY_KEY),
            (words.PLEX_PLAYLISTS_ORDER_FIELD, BY_FIELD),
        ):
            self.order.addItem(name(), value)
        line.addWidget(self.order, 1)
        self.info_button = QPushButton()
        self.info_button.setObjectName("playlistOrderInfoButton")
        self.info_button.setProperty("settingInfo", True)
        self.info_button.setFixedSize(INFO_BUTTON_SIZE, INFO_BUTTON_SIZE)
        self.info_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.info_button.setAccessibleName(words.RECIPE_EDITOR_ABOUT_ORDER())
        self.info_button.setToolTip(words.RECIPE_EDITOR_ABOUT_ORDER())
        set_action_icon(self.info_button, "setting info", size=18)
        self.info_button.setIconSize(QSize(16, 16))
        line.addWidget(self.info_button)
        column.addLayout(line)
        self.field_row = QWidget()
        fields = QVBoxLayout(self.field_row)
        fields.setContentsMargins(0, 0, 0, 0)
        self.field = searchable(shrinking(QComboBox()))
        self.then_field = searchable(shrinking(QComboBox()))
        self.then_field.setAccessibleName(menus.LIST_THEN())
        self.then_field.addItem(menus.LIST_NO_SECOND(), None)
        self.field.setAccessibleName(words.PLEX_PLAYLISTS_ORDER_BY())
        first = ("musical_key", "energy", "bpm")
        for key in sorted(PLAYLIST_FIELD_LABELS, key=lambda k: first.index(k) if k in first else 3):
            self.field.addItem(field_label(key), key)
            self.then_field.addItem(field_label(key), key)
        fields.addWidget(self.field, 1)
        self.direction = QComboBox()
        self.direction.setAccessibleName(words.RECIPE_EDITOR_DIRECTION())
        self.direction.addItem(words.RECIPE_EDITOR_ASCENDING(), False)
        self.direction.addItem(words.RECIPE_EDITOR_DESCENDING(), True)
        fields.addWidget(self.direction)
        fields.addWidget(note(menus.LIST_THEN()))
        fields.addWidget(self.then_field)
        self.then_direction = QComboBox()
        self.then_direction.setAccessibleName(
            menus.LIST_THEN() + " · " + words.RECIPE_EDITOR_DIRECTION()
        )
        self.then_direction.addItem(words.RECIPE_EDITOR_ASCENDING(), False)
        self.then_direction.addItem(words.RECIPE_EDITOR_DESCENDING(), True)
        fields.addWidget(self.then_direction)
        column.addWidget(self.field_row)
        self.note = note()
        column.addWidget(self.note)
        self._show()
        self.order.currentIndexChanged.connect(self._changed)
        self.order.activated.connect(self._activated)
        self.field.currentIndexChanged.connect(self._changed)
        self.direction.currentIndexChanged.connect(self._changed)
        self.then_field.currentIndexChanged.connect(self._changed)
        self.then_direction.currentIndexChanged.connect(self._changed)
        for picker in (self.field, self.then_field):
            if (edit := picker.lineEdit()) is not None:
                edit.textEdited.connect(self._changed)

    def secondary(self) -> Document:
        if self.order.currentData() != BY_FIELD or not self.then_field.currentData():
            return {}
        return {
            "then_by": self.then_field.currentData(),
            "then_descending": bool(self.then_direction.currentData()),
        }

    def incomplete(self) -> bool:
        return self.order.currentData() == BY_FIELD and (
            self.then_field.currentData() == self.field.currentData()
            or any(
                (edit := p.lineEdit()) is not None and edit.isModified()
                for p in (self.field, self.then_field)
            )
        )

    def _changed(self) -> None:
        self._show()
        self.changed.emit()

    def _activated(self, index: int) -> None:
        if self.order.itemData(index) == RANDOM:
            self.shuffled.emit()

    def _show(self) -> None:
        kind = self.order.currentData()
        self.field_row.setVisible(kind == BY_FIELD)
        self.then_direction.setVisible(bool(self.then_field.currentData()))
        model = self.then_field.model()
        if isinstance(model, QStandardItemModel):
            for i in range(1, self.then_field.count()):
                model.item(i).setEnabled(self.then_field.itemData(i) != self.field.currentData())
        text = {
            RANDOM: words.PLEX_PLAYLISTS_RANDOM_NOTE,
            BY_KEY: words.RECIPE_EDITOR_PREFER,
        }.get(kind)
        self.note.setText("" if text is None else text())
        self.note.setVisible(text is not None)

    def value(self) -> tuple[str, bool]:
        """The order (``as_listed``, ``random``, ``key_and_energy`` or a field) and whether it
        runs downwards."""

        kind = str(self.order.currentData())
        if kind != BY_FIELD:
            return kind, False
        return str(self.field.currentData()), bool(self.direction.currentData())

    def set_value(
        self,
        order: str | None,
        *,
        descending: bool = False,
        then_by: str | None = None,
        then_descending: bool = False,
    ) -> None:
        self.then_field.setCurrentIndex(max(0, self.then_field.findData(then_by)))
        self.then_field.setEditText(self.then_field.itemText(self.then_field.currentIndex()))
        self.then_direction.setCurrentIndex(int(then_descending))
        self.field.setCurrentIndex(self.field.findData("title"))
        index = self.order.findData(order or LISTED)
        if index < 0:
            index = self.order.findData(BY_FIELD)
            self.field.setCurrentIndex(max(0, self.field.findData(order)))
        self.field.setEditText(self.field.itemText(self.field.currentIndex()))
        self.order.setCurrentIndex(index)
        self.direction.setCurrentIndex(1 if descending else 0)
        self._show()

    def allow_by_key(self, allowed: bool) -> None:
        """A fixed list of tracks can't be ordered by key and energy."""

        index = self.order.findData(BY_KEY)
        self._model.item(index).setEnabled(allowed)
        if not allowed and self.order.currentIndex() == index:
            self.order.setCurrentIndex(0)


class PlaylistDestination(QWidget):
    """A new Plex playlist, one that exists, or a playlist file, and the name. ``renamed``: only
    the name changed, which changes no song of the playlist."""

    changed = Signal()
    renamed = Signal()

    def __init__(
        self,
        choose_path: Callable[[QWidget, str], str] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._choose_path = choose_path or _ask_for_path
        self._default_folder = ""
        self._titles: dict[str, str] = {}
        self._title_counts: Counter[str] = Counter()
        self._own: str | None = None
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        self.group = QButtonGroup(self)
        self.buttons: dict[str, QRadioButton] = {}
        for value, name in (
            (TO_NEW, words.PLEX_PLAYLISTS_TO_NEW),
            (TO_EXISTING, words.PLEX_PLAYLISTS_TO_EXISTING),
            (TO_FILE, words.PLEX_PLAYLISTS_TO_FILE),
        ):
            button = QRadioButton(name())
            button.setProperty("settingsTransparent", True)
            self.group.addButton(button)
            self.buttons[value] = button
        column.addWidget(self.buttons[TO_NEW])
        column.addWidget(self.buttons[TO_EXISTING])
        self._smart: set[str] = set()
        self.existing_note = note()
        column.addWidget(self.existing_note)
        self.plex_setup = QPushButton(words.LISTS_PLEX_SETUP())
        column.addWidget(self.plex_setup)
        self.playlist = searchable(shrinking(QComboBox()))
        self._counts: dict[str, int] = {}
        if (edit := self.playlist.lineEdit()) is not None:
            edit.textEdited.connect(self._filter_target)
        self.playlist.setAccessibleName(words.RECIPE_EDITOR_DESTINATION())
        self.playlist.setPlaceholderText(words.PLEX_PLAYLISTS_CHOOSE_PLAYLIST())
        column.addWidget(self.playlist)
        column.addWidget(self.buttons[TO_FILE])
        self.file_help = note(words.PLEX_PLAYLISTS_TO_FILE_WHY())
        self.file_setup = QPushButton(words.LISTS_NAV_SETUP())
        column.addWidget(self.file_help)
        column.addWidget(self.file_setup)
        self.file_row = QWidget()
        line = QHBoxLayout(self.file_row)
        line.setContentsMargins(0, 0, 0, 0)
        self.path = QLineEdit()
        self.path.setAccessibleName(words.RECIPE_EDITOR_PATH())
        self.path.setPlaceholderText(words.RECIPE_EDITOR_CHOOSE_FILE())
        line.addWidget(self.path, 1)
        self.browse_button = QPushButton(words.RECIPE_EDITOR_BROWSE())
        self.browse_button.setAutoDefault(False)
        self.browse_button.setProperty("actionIcon", "none")
        self.browse_button.clicked.connect(self._browse)
        line.addWidget(self.browse_button)
        column.addWidget(self.file_row)
        self.name_label = note()
        column.addWidget(self.name_label)
        self.name = QLineEdit()
        self._follow_destination = True
        self.name.textEdited.connect(self._name_edited)
        self.name.setMaxLength(120)
        self.name_label.setBuddy(self.name)
        column.addWidget(self.name)
        self.name_note = note()
        column.addWidget(self.name_note)
        self.buttons[TO_NEW].setChecked(True)
        self.set_targets((), file_available=False, default_folder="")
        self.group.buttonToggled.connect(self._toggled)
        self.playlist.currentIndexChanged.connect(self._changed)
        self.path.textChanged.connect(self._changed)
        self.name.textChanged.connect(self._renamed)

    @property
    def kind(self) -> str:
        return next(value for value, button in self.buttons.items() if button.isChecked())

    def set_targets(
        self, targets: Sequence[Document], *, file_available: bool, default_folder: str
    ) -> None:
        """The playlists in Plex that can be updated, and whether a file can be written."""

        kept = self.playlist.currentData()
        self._default_folder = default_folder
        self._titles = {str(row["rating_key"]): str(row["title"]) for row in targets}
        self._title_counts = Counter(title.casefold() for title in self._titles.values())
        self._counts = {
            str(row["rating_key"]): int(row["leaf_count"])
            for row in targets
            if row.get("leaf_count") is not None
        }
        self.playlist.blockSignals(True)
        self.playlist.clear()
        self._smart = {str(row["rating_key"]) for row in targets if row.get("smart")}
        for key in self._titles:
            self.playlist.addItem("", key)
            if key in self._smart:
                model = self.playlist.model()
                if isinstance(model, QStandardItemModel):
                    model.item(self.playlist.count() - 1).setEnabled(False)
        self.existing_note.setVisible(not targets or len(self._smart) == len(targets))
        self.existing_note.setText(
            words.PLAYLIST_SMART_ONLY() if self._smart else words.PLEX_PLAYLISTS_TO_EXISTING_WHY()
        )
        self.playlist.setCurrentIndex(self.playlist.findData(kept) if kept else -1)
        self.playlist.blockSignals(False)
        self._name_playlists()
        self.plex_setup.setVisible(not targets)
        self.file_help.setVisible(not file_available)
        self.file_setup.setVisible(not file_available)
        for value, available, why in (
            (TO_EXISTING, bool(targets), words.PLEX_PLAYLISTS_TO_EXISTING_WHY()),
            (TO_FILE, file_available, words.PLEX_PLAYLISTS_TO_FILE_WHY()),
        ):
            button = self.buttons[value]
            button.setEnabled(available or button.isChecked())
            if not available:
                button.setStyleSheet("QRadioButton:disabled {color: palette(placeholder-text);}")
            else:
                button.setStyleSheet("")
            button.setToolTip("" if available else why)
            button.setAccessibleDescription("" if available else why)
        self._show()

    def named(self, title: str, key: object) -> str:
        """A playlist's title; its Plex number too when another playlist has that title."""

        folded = title.casefold()
        same = self._title_counts[folded] > int(self._titles.get(str(key), "").casefold() == folded)
        return f"{title} · #{key}" if key and same else title

    def _name_playlists(self) -> None:
        for index in range(self.playlist.count()):
            key = str(self.playlist.itemData(index))
            title = self._titles.get(key)
            text = words.RECIPE_PREVIEW_MISSING(id=key) if title is None else self.named(title, key)
            if key in self._smart:
                text = words.PLAYLIST_SMART(name=text)
            elif key == self._own:
                text = words.PLEX_PLAYLISTS_MADE_BY(name=text)
            if key in self._counts:
                text = words.PLAYLIST_CHOICE(label=text, count=f"{self._counts[key]:,}")
            self.playlist.setItemText(index, text)
            self.playlist.setItemData(index, text, Qt.ItemDataRole.ToolTipRole)
            self.playlist.setItemData(index, title, NAME_ROLE)

    def _filter_target(self, text: str) -> None:
        # Typing even one character revokes the old destination until another explicit pick.
        if self.playlist.currentIndex() >= 0:
            from PySide6.QtCore import QSignalBlocker

            with QSignalBlocker(self.playlist):
                self.playlist.setCurrentIndex(-1)
                self.playlist.setEditText(text)
        self.changed.emit()

    def set_value(self, *, playlist_key: str | None, file_path: str | None, name: str) -> None:
        """Show where a recipe's playlist goes."""

        self._own = playlist_key
        if playlist_key is not None and self.playlist.findData(playlist_key) < 0:
            self.playlist.addItem("", playlist_key)
        self._name_playlists()
        self.playlist.setCurrentIndex(self.playlist.findData(playlist_key) if playlist_key else -1)
        self.path.setText(file_path or "")
        kind = TO_FILE if file_path else TO_EXISTING if playlist_key else TO_NEW
        self.buttons[kind].setEnabled(True)
        self.buttons[kind].setChecked(True)
        self.name.setText(name)
        self._follow_destination = not name
        self._show()

    @property
    def playlist_key(self) -> str | None:
        """The playlist to update; None for a new one, for a file and while none is chosen."""

        key = self.playlist.currentData()
        if str(key) in self._smart:
            return None
        return str(key) if self.kind == TO_EXISTING and key is not None else None

    @property
    def title(self) -> str:
        """What the playlist is called where it goes, as the list of playlists shows it."""

        if self.kind == TO_EXISTING:
            key = self.playlist_key or ""
            return self.named(self._titles.get(key, ""), key)
        if self.kind == TO_FILE:
            return Path(self.path.text().strip()).name
        return self.name.text().strip()

    @property
    def name_taken(self) -> bool:
        """A new playlist would get the name of one that is in Plex already."""

        name = self.name.text().strip().casefold()
        return self.kind == TO_NEW and any(
            title.casefold() == name for title in self._titles.values()
        )

    @property
    def file_missing(self) -> bool:
        """Whether the playlist file has no usable path yet."""

        text = self.path.text().strip()
        path = Path(text)
        return self.kind == TO_FILE and not (
            path.is_absolute()
            and path.suffix.lower() == ".m3u"
            and ".." not in path.parts
            and text.isprintable()
        )

    def missing(self) -> str:
        """What still has to be entered before the playlist can be written, in words."""

        if self.kind == TO_EXISTING and self.playlist_key in self._smart:
            return words.PLAYLIST_SMART_ONLY()
        if self.kind == TO_EXISTING and self.playlist_key is None:
            return words.PLEX_PLAYLISTS_CHOOSE_PLAYLIST()
        if self.file_missing:
            return words.RECIPE_EDITOR_ABSOLUTE()
        if not self.name.text().strip():
            return words.PLEX_PLAYLISTS_NAME_FIRST()
        if not self.name.text().strip().isprintable():
            return words.PLEX_PLAYLISTS_NAME_SIGNS()
        if self.name_taken:
            return words.M3U_FREE()
        return ""

    def _browse(self) -> None:
        path = self._choose_path(self, self.path.text().strip() or self._default_folder)
        if path:
            self.path.setText(path if Path(path).suffix else f"{path}.m3u")

    def _toggled(self, _button: object, checked: bool) -> None:
        # Two buttons change at every choice: one report is enough.
        if checked:
            self._changed()

    def _changed(self) -> None:
        if self._follow_destination and self.playlist_key:
            self.name.setText(self._titles.get(self.playlist_key, ""))
        self._show()
        self.changed.emit()

    def _name_edited(self, _text: str) -> None:
        self._follow_destination = False

    def _renamed(self) -> None:
        self._show()
        self.renamed.emit()

    def _show(self) -> None:
        kind = self.kind
        self.playlist.setVisible(kind == TO_EXISTING)
        self.file_row.setVisible(kind == TO_FILE)
        label = {
            TO_NEW: words.PLEX_PLAYLISTS_NEW_NAME,
            TO_EXISTING: words.PLEX_PLAYLISTS_RECIPE_NAME,
            TO_FILE: words.RECIPE_EDITOR_NAME,
        }[kind]()
        self.name_label.setText(label)
        self.name.setAccessibleName(label)
        self.name_note.setVisible(self.name_taken)
        if self.name_taken:
            self.name_note.setText(words.PLEX_PLAYLISTS_NAME_TAKEN(name=self.name.text().strip()))


def ask_to_leave(parent: QWidget, name: str, why_not_saved: str) -> str:
    """Edits of a recipe (``name``; none for a new one) are not saved: "save", "drop" or "stay".
    With a reason why they can't be saved, only the other two are offered."""

    box = show_notice("box", parent.window())
    box.setObjectName("playlistLeavePrompt")
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle(words.PLEX_PLAYLISTS_UNSAVED())
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setText(words.PLEX_PLAYLISTS_LEAVE(name=name) if name else words.PLEX_PLAYLISTS_LEAVE_NEW())
    box.setInformativeText(why_not_saved or words.PLEX_PLAYLISTS_LEAVE_HINT())
    role = QMessageBox.ButtonRole
    save = (
        None if why_not_saved else box.addButton(words.PLEX_PLAYLISTS_LEAVE_SAVE(), role.AcceptRole)
    )
    drop = box.addButton(words.PLEX_PLAYLISTS_LEAVE_DROP(), role.DestructiveRole)
    stay = box.addButton(words.PLEX_PLAYLISTS_LEAVE_STAY(), role.RejectRole)
    box.setDefaultButton(save or stay)
    box.setEscapeButton(stay)
    box.exec()
    clicked = box.clickedButton()
    box.deleteLater()
    if save is not None and clicked is save:
        return "save"
    return "drop" if clicked is drop else "stay"


def _ask_for_path(parent: QWidget, start: str) -> str:
    path, _selected_filter = QFileDialog.getSaveFileName(
        parent,
        words.RECIPE_EDITOR_CHOOSE_PATH(),
        start,
        words.RECIPE_EDITOR_EXTENSION(),
        options=QFileDialog.Option.DontConfirmOverwrite,
    )
    return path


__all__ = [
    "BY_FIELD",
    "BY_KEY",
    "LISTED",
    "RANDOM",
    "TO_EXISTING",
    "TO_FILE",
    "TO_NEW",
    "PlaylistDestination",
    "PlaylistOrder",
    "WarningRow",
    "ask_to_leave",
    "heading",
    "note",
    "shrinking",
]
