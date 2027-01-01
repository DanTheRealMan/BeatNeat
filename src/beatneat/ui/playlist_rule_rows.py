"""A playlist recipe's rules, each as a sentence ("Genre is Rock") that opens for changes (0.9.9).

``PlaylistRules`` keeps one editor for each rule a recipe can have once (genre branch, key, mood,
Energy, Feel, decade, BPM, recently fixed) and one for each further field rule. A rule that is
not in the recipe has no row. ``rule`` answers what the recipe stores; nothing here reads or
writes anything.
"""

from __future__ import annotations

import html
from collections.abc import Callable, Iterable, Mapping
from typing import Any, Final, cast

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.playlist_audio_facts import tag_key
from beatneat.audio.mood_calibration import MOOD_CONFIDENCE_BAR
from beatneat.audio.mood_profile import CALIBRATION
from beatneat.domain.musical_tag_values import MOODS
from beatneat.domain.playlist_order import CAMELOT_KEYS
from beatneat.domain.playlist_recipe_fields import (
    ADDITIONAL_PLAYLIST_FIELDS,
    PlaylistField,
    PlaylistMetadataRule,
    PlaylistRuleOperator,
    playlist_field_operators,
    playlist_numeric_rule_field,
)
from beatneat.domain.plex_playlist_recipe import PlaylistAxisRange
from beatneat.messages import Message, display_number, viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.action_icons import install_menu_painting, set_action_icon
from beatneat.ui.exact_values import show_number
from beatneat.ui.local_lookups import TEXT_FIELDS, LibraryIndex, LoadOnFocus, Suggestions
from beatneat.ui.theme_restyle import restyle

type Document = dict[str, Any]

NUMERIC_RANGE: Final = "numeric_range"
MAX_FIELD_RULES: Final = 25
FIELD_NAMES: Final[dict[PlaylistField, Message]] = {
    "title": words.RECIPE_FIELD_TITLE,
    "artist": words.RECIPE_FIELD_ARTIST,
    "album": words.RECIPE_FIELD_ALBUM,
    "album_artist": words.RECIPE_FIELD_ALBUM_ARTIST,
    "genre": words.RECIPE_FIELD_GENRE,
    "date": words.RECIPE_FIELD_DATE,
    "year": words.RECIPE_FIELD_YEAR,
    "decade": words.RECIPE_FIELD_DECADE,
    "track": words.RECIPE_FIELD_TRACK,
    "track_total": words.RECIPE_FIELD_TRACK_TOTAL,
    "disc": words.RECIPE_FIELD_DISC,
    "disc_total": words.RECIPE_FIELD_DISC_TOTAL,
    "composer": words.RECIPE_FIELD_COMPOSER,
    "producer": words.RECIPE_FIELD_PRODUCER,
    "publisher": words.RECIPE_FIELD_PUBLISHER,
    "filename": words.RECIPE_FIELD_FILENAME,
    "format": words.RECIPE_FIELD_FORMAT,
    "quality": words.RECIPE_FIELD_QUALITY,
    "duration": words.RECIPE_FIELD_DURATION,
    "size": words.RECIPE_FIELD_SIZE,
    "bitrate": words.RECIPE_FIELD_BITRATE,
    "sample_rate": words.RECIPE_FIELD_SAMPLE_RATE,
    "channels": words.RECIPE_FIELD_CHANNELS,
    "artwork_count": words.RECIPE_FIELD_ARTWORK_COUNT,
    "date_added": words.RECIPE_FIELD_DATE_ADDED,
    "date_modified": words.RECIPE_FIELD_DATE_MODIFIED,
    "date_inspected": words.RECIPE_FIELD_DATE_INSPECTED,
    "integrity": words.RECIPE_FIELD_INTEGRITY,
    "bpm": words.RECIPE_FIELD_BPM,
    "musical_key": words.RECIPE_FIELD_MUSICAL_KEY,
    "mood": words.RECIPE_FIELD_MOOD,
    "energy": words.RECIPE_FIELD_ENERGY,
    "valence": words.RECIPE_FIELD_VALENCE,
    "recently_fixed": words.RECIPE_FIELD_RECENTLY_FIXED,
}
AXES: Final = {"energy": words.RECIPE_FIELD_ENERGY, "valence": words.RECIPE_FIELD_VALENCE}
_COMPARISONS: Final[dict[PlaylistRuleOperator, tuple[Message, Message]]] = {
    "is": (words.RECIPE_METADATA_IS, words.PLEX_PLAYLISTS_RULE_IS),
    "contains": (words.RECIPE_METADATA_CONTAINS, words.PLEX_PLAYLISTS_RULE_CONTAINS),
    "at_least": (words.RECIPE_METADATA_LOWER, words.PLEX_PLAYLISTS_RULE_LEAST),
    "at_most": (words.RECIPE_METADATA_UPPER, words.PLEX_PLAYLISTS_RULE_MOST),
}
_BANDS: Final = {
    "energy": (
        ("Low", words.RECIPE_PREVIEW_LOW, "<"),
        ("High", words.RECIPE_PREVIEW_HIGH, ">"),
        CALIBRATION.energy_sign_split,
    ),
    "valence": (
        ("Negative", words.RECIPE_PREVIEW_NEGATIVE, "<"),
        ("Positive", words.RECIPE_PREVIEW_POSITIVE, ">"),
        CALIBRATION.valence_sign_split,
    ),
}
_MOOD_NAMES: Final = {
    "Upbeat": words.RECIPE_PREVIEW_UPBEAT,
    "Tense": words.RECIPE_PREVIEW_TENSE,
    "Calm": words.RECIPE_PREVIEW_CALM,
    "Melancholy": words.RECIPE_PREVIEW_MELANCHOLY,
}
# The rules a recipe can have once, in the order of the Add rule menu.
_SINGLE: Final[dict[str, Message]] = {
    "genre_branch": words.RECIPE_EDITOR_BRANCH,
    "decade": words.RECIPE_EDITOR_DECADE,
    "bpm": words.RECIPE_EDITOR_BPM,
    "musical_key": words.RECIPE_EDITOR_MUSICAL_KEY,
    "mood": words.RECIPE_EDITOR_MOOD,
    "energy": words.RECIPE_FIELD_ENERGY,
    "valence": words.RECIPE_FIELD_VALENCE,
    "recently_fixed": words.RECIPE_EDITOR_FIXED,
}
# Marks around a value while its sentence is put together, so that it can stand in bold.
_BOLD: Final = ("\ue000", "\ue001")


def field_label(key: PlaylistField) -> str:
    return FIELD_NAMES[key]()


def _say(message: Message, *, bold: tuple[str, ...], **values: object) -> tuple[str, str]:
    """A sentence as plain text and as markup with the values named in ``bold`` in bold."""

    marked = {
        key: f"{_BOLD[0]}{value}{_BOLD[1]}" if key in bold else value
        for key, value in values.items()
    }
    markup = html.escape(message(**marked))
    return message(**values), markup.replace(_BOLD[0], "<b>").replace(_BOLD[1], "</b>")


def _note(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("toolPageScopeNote")
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


class _Sentence(QPushButton):
    """A button whose words wrap and can be partly bold."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("playlistRuleSentence")
        self.setProperty("kind", "quiet")
        self.setProperty("actionIcon", "none")
        self.setCheckable(True)
        self.setAutoDefault(False)
        self.setToolTip(words.PLEX_PLAYLISTS_RULE_TIP())
        column = QVBoxLayout(self)
        column.setContentsMargins(8, 5, 4, 5)
        self.label = QLabel()
        self.label.setObjectName("toolPageWhyText")
        self.label.setTextFormat(Qt.TextFormat.RichText)
        self.label.setWordWrap(True)
        self.label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        column.addWidget(self.label)

    def set_words(self, plain: str, markup: str) -> None:
        self.setAccessibleName(plain)
        self.label.setText(markup)

    def sizeHint(self) -> QSize:
        layout = self.layout()
        return super().sizeHint() if layout is None else layout.sizeHint()

    def minimumSizeHint(self) -> QSize:
        layout = self.layout()
        return super().minimumSizeHint() if layout is None else layout.minimumSize()


class RuleRow(QFrame):
    """One rule: its sentence, a button that removes it, and its editor while it is open."""

    opened = Signal()
    removed = Signal()

    def __init__(
        self,
        key: str,
        editor: QWidget,
        describe: Callable[[], tuple[str, str]],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("toolPageScopeCard")
        self.key = key
        self.editor = editor
        self._describe = describe
        grid = QGridLayout(self)
        grid.setContentsMargins(4, 2, 4, 2)
        grid.setHorizontalSpacing(2)
        grid.setColumnStretch(0, 1)
        self.sentence = _Sentence()
        self.sentence.clicked.connect(self.opened)
        grid.addWidget(self.sentence, 0, 0)
        self.remove_button = QPushButton()
        set_action_icon(self.remove_button, "close", size=16)
        self.remove_button.setObjectName("playlistRuleRemove")
        self.remove_button.setProperty("kind", "quiet")
        self.remove_button.setProperty("actionIcon", "none")
        self.remove_button.setAutoDefault(False)
        self.remove_button.setFixedWidth(34)
        self.remove_button.clicked.connect(self.removed)
        grid.addWidget(self.remove_button, 0, 1, Qt.AlignmentFlag.AlignTop)
        editor.setProperty("settingsTransparent", True)
        grid.addWidget(editor, 1, 0, 1, 2)
        self.set_open(False)
        self.refresh()

    def refresh(self) -> None:
        plain, markup = self._describe()
        self.sentence.set_words(plain, markup)
        name = words.PLEX_PLAYLISTS_REMOVE_RULE(rule=plain)
        self.remove_button.setAccessibleName(name)
        self.remove_button.setToolTip(name)

    @property
    def words(self) -> str:
        return self._describe()[0]

    def set_open(self, open_: bool) -> None:
        self.editor.setVisible(open_)
        self.sentence.setChecked(open_)
        if bool(self.property("chosen")) != open_:
            self.setProperty("chosen", open_)
            restyle(self)


class FieldRule(QWidget):
    """The editor of a rule on one further field: a comparison and a value."""

    changed = Signal()

    def __init__(self, field: PlaylistField, rule: PlaylistMetadataRule | None = None) -> None:
        super().__init__()
        self.field = field
        line = QHBoxLayout(self)
        line.setContentsMargins(8, 0, 8, 8)
        self.comparison = QComboBox()
        self.comparison.setAccessibleName(words.RECIPE_METADATA_COMPARISON())
        for operator in playlist_field_operators(field):
            self.comparison.addItem(_COMPARISONS[operator][0](), operator)
        self.value = QLineEdit()
        self.value.setAccessibleName(words.RECIPE_METADATA_RULE_VALUE())
        self.value.setPlaceholderText(
            words.RECIPE_METADATA_NUMBER()
            if playlist_numeric_rule_field(field)
            else words.RECIPE_METADATA_VALUE()
        )
        if rule is not None:
            self.comparison.setCurrentIndex(self.comparison.findData(rule.operator))
            self.value.setText(str(rule.value))
        self.comparison.currentIndexChanged.connect(self.changed)
        self.value.textChanged.connect(self.changed)
        line.addWidget(self.comparison)
        line.addWidget(self.value, 1)

    def describe(self) -> tuple[str, str]:
        name, text = field_label(self.field), self.value.text().strip()
        if not text:
            return _say(words.PLEX_PLAYLISTS_RULE_OPEN, bold=(), field=name)
        operator = cast("PlaylistRuleOperator", self.comparison.currentData())
        return _say(_COMPARISONS[operator][1], bold=("value",), field=name, value=text)

    def rule(self) -> Document:
        text = self.value.text().strip()
        operator = cast("PlaylistRuleOperator", self.comparison.currentData())
        try:
            value = float(text) if playlist_numeric_rule_field(self.field) else text
            rule = PlaylistMetadataRule(field=self.field, operator=operator, value=value)
        except (ValueError, OverflowError) as error:
            raise ValueError(
                words.RECIPE_METADATA_INVALID(field=field_label(self.field))
            ) from error
        return rule.model_dump(mode="json")


class PlaylistRules(QWidget):
    """All rules of the recipe on the page; every track must match each of them."""

    changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("playlistRules")
        self._loading = False
        self.rows: dict[str, RuleRow] = {}
        self.field_rows: list[tuple[FieldRule, RuleRow]] = []
        self._available: Mapping[str, dict[str, int]] = {}
        self.music_folder = ""
        self._list = QVBoxLayout(self)
        self._list.setContentsMargins(0, 0, 0, 0)
        self._list.setSpacing(6)
        self.empty_note = _note(words.PLEX_PLAYLISTS_NO_RULES())
        self._list.addWidget(self.empty_note)
        self.pickers = {
            "genre_branch": self._picker(words.RECIPE_EDITOR_BRANCH(), ()),
            "musical_key": self._picker(
                words.RECIPE_EDITOR_MUSICAL_KEY(),
                (
                    (f"{key} · {index}{mode}", key)
                    for index, pair in enumerate(CAMELOT_KEYS, 1)
                    for mode, spellings in zip(("A", "B"), pair, strict=True)
                    for key in spellings.split()
                ),
            ),
            "mood": self._picker(
                words.RECIPE_EDITOR_MOOD(), ((_MOOD_NAMES[mood](), mood) for mood in MOODS)
            ),
        }
        self.ranges: dict[str, tuple[QLineEdit, QLineEdit]] = {}
        self._axis_parts: dict[str, tuple[QWidget, QLabel, QLabel]] = {}
        for axis in AXES:
            self.pickers[axis] = self._axis_picker(axis)
        self.decade = self._picker(words.RECIPE_EDITOR_DECADE(), ())
        self.bpm = (
            self._bpm(words.RECIPE_EDITOR_MIN_BPM()),
            self._bpm(words.RECIPE_EDITOR_MAX_BPM()),
        )
        self.bpm_variants = QCheckBox(words.PLAYLIST_BPM_VARIANTS())
        self.bpm_variants.setAccessibleName(words.PLAYLIST_BPM_VARIANTS())
        self.bpm_variants.setMinimumHeight(24)
        self.bpm_variants.toggled.connect(self._edited)
        self.days = QSpinBox()
        self.days.setAccessibleName(words.RECIPE_EDITOR_DAYS())
        self.days.setRange(1, 3650)
        self.days.setValue(30)
        self.days.valueChanged.connect(self._edited)
        for key in _SINGLE:
            self._add_single(key)
        self.add_button = QPushButton(words.PLEX_PLAYLISTS_ADD_RULE())
        self.add_button.setObjectName("playlistAddRule")
        self.add_button.setProperty("actionIcon", "add")
        self.add_button.setAutoDefault(False)
        self.add_menu = QMenu(self.add_button)
        install_menu_painting(self.add_menu)
        self.actions_by_key = {
            key: self.add_menu.addAction(name(), self._starts(self.add_rule, key))
            for key, name in _SINGLE.items()
        }
        self.add_menu.addSeparator()
        self.field_menu = QMenu(words.PLEX_PLAYLISTS_MORE_FIELDS(), self.add_menu)
        install_menu_painting(self.field_menu)
        for field in ADDITIONAL_PLAYLIST_FIELDS:
            self.field_menu.addAction(field_label(field), self._starts(self.add_field_rule, field))
        self.add_menu.addMenu(self.field_menu)
        self.add_button.setMenu(self.add_menu)
        self._list.addWidget(self.add_button, 0, Qt.AlignmentFlag.AlignLeft)
        self._show()

    @staticmethod
    def _starts(add: Callable[[Any], object], key: str) -> Callable[[], None]:
        def start() -> None:
            add(key)

        return start

    # The editors ----------------------------------------------------------------------------

    def _picker(self, label: str, options: Iterable[tuple[str, str]]) -> QComboBox:
        field = QComboBox()
        field.setAccessibleName(label)
        field.setMaxVisibleItems(16)
        field.setMinimumContentsLength(9)
        field.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        field.addItem(words.RECIPE_EDITOR_ANY(), None)
        for name, key in options:
            field.addItem(name, key)
        field.currentIndexChanged.connect(self._edited)
        return field

    def _axis_picker(self, axis: str) -> QComboBox:
        label = AXES[axis]()
        lower, upper, split = _BANDS[axis]
        threshold = display_number(split, decimals=2)
        picker = self._picker(
            label,
            (
                *((f"{name()} · {sign} {threshold}", key) for key, name, sign in (lower, upper)),
                (words.RECIPE_PREVIEW_NO_BAND(), "Unknown"),
                (words.RECIPE_EDITOR_NUMERIC(), NUMERIC_RANGE),
            ),
        )
        picker.setToolTip(
            words.RECIPE_PREVIEW_BAND(axis=label, confidence=f"{MOOD_CONFIDENCE_BAR:.0%}")
        )
        picker.setItemData(
            picker.findData("Unknown"),
            words.RECIPE_PREVIEW_NO_BAND_HINT(),
            Qt.ItemDataRole.ToolTipRole,
        )
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        fields = QLineEdit(), QLineEdit()
        bounds = words.RECIPE_EDITOR_MINIMUM(), words.RECIPE_EDITOR_MAXIMUM()
        for field, bound in zip(fields, bounds, strict=True):
            field.setAccessibleName(words.RECIPE_PREVIEW_SCORE(bound=bound, axis=label))
            field.setPlaceholderText(bound)
            field.setMaxLength(32)
            field.textChanged.connect(self._edited)
            line.addWidget(field)
        self.ranges[axis] = fields
        self._axis_parts[axis] = (
            row,
            _note(words.RECIPE_PREVIEW_RANGE_HINT()),
            _note(words.RECIPE_PREVIEW_NO_BAND_HINT()),
        )
        return picker

    def _bpm(self, label: str) -> QDoubleSpinBox:
        field = QDoubleSpinBox()
        field.setAccessibleName(label)
        field.setDecimals(1)
        field.setRange(0, 999)
        field.setSpecialValueText(words.RECIPE_EDITOR_ANY())
        field.valueChanged.connect(self._edited)
        return field

    def _add_single(self, key: str) -> None:
        # The row stands in its place before its editor is filled: Qt restyles everything
        # inside a widget that moves into another one.
        editor = QWidget(self)
        row = RuleRow(key, editor, lambda: self._describe(key), self)
        row.hide()
        self.rows[key] = row
        self._list.insertWidget(self._list.count(), row)
        form = QFormLayout(editor)
        form.setContentsMargins(8, 0, 8, 8)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        if key == "bpm":
            for field in self.bpm:
                form.addRow(field.accessibleName(), field)
            form.addRow(self.bpm_variants)
        elif key == "decade":
            form.addRow(self.decade)
        elif key == "recently_fixed":
            form.addRow(words.RECIPE_EDITOR_DAYS(), self.days)
        else:
            form.addRow(self.pickers[key])
            for part in self._axis_parts.get(key, ()):
                form.addRow(part)
        row.opened.connect(lambda: self.open_row(row))
        row.removed.connect(lambda: self.remove_rule(key))

    # What a rule says -----------------------------------------------------------------------

    def _describe(self, key: str) -> tuple[str, str]:
        name = _SINGLE[key]() if key != "genre_branch" else words.RECIPE_FIELD_GENRE()
        if key == "recently_fixed":
            plain = words.PLEX_PLAYLISTS_RULE_FIXED(n=self.days.value())
            return plain, html.escape(plain)
        if key == "bpm":
            if self.bpm_variants.isChecked():
                name = f"{name} ({words.PLAYLIST_BPM_VARIANTS()})"
            low, high = (
                display_number(field.value(), decimals=field.decimals()) for field in self.bpm
            )
            low, high = low.removesuffix(".0"), high.removesuffix(".0")
            if self.bpm[0].value() and self.bpm[1].value():
                message = words.PLEX_PLAYLISTS_RULE_RANGE
                return _say(message, bold=("low", "high"), field=name, low=low, high=high)
            if self.bpm[0].value():
                message = words.PLEX_PLAYLISTS_RULE_LEAST
                return _say(message, bold=("value",), field=name, value=low)
            if self.bpm[1].value():
                message = words.PLEX_PLAYLISTS_RULE_MOST
                return _say(message, bold=("value",), field=name, value=high)
            return _say(words.PLEX_PLAYLISTS_RULE_OPEN, bold=(), field=name)
        picker = self.decade if key == "decade" else self.pickers[key]
        if picker.currentData() is None:
            return _say(words.PLEX_PLAYLISTS_RULE_OPEN, bold=(), field=name)
        if picker.currentData() == NUMERIC_RANGE:
            low, high = (field.text().strip() or "…" for field in self.ranges[key])
            message = words.PLEX_PLAYLISTS_RULE_RANGE
            return _say(message, bold=("low", "high"), field=name, low=low, high=high)
        value = picker.currentText()
        return _say(words.PLEX_PLAYLISTS_RULE_IS, bold=("value",), field=name, value=value)

    def _set(self, key: str) -> bool:
        """Whether a rule of the list has a value (a new row has none yet)."""

        if key == "recently_fixed":
            return True
        if key == "bpm":
            return any(field.value() for field in self.bpm)
        picker = self.decade if key == "decade" else self.pickers[key]
        return picker.currentData() is not None

    @property
    def shown(self) -> tuple[str, ...]:
        """The single rules that have a row, by key."""

        return tuple(key for key, row in self.rows.items() if not row.isHidden())

    @property
    def count(self) -> int:
        """How many rules narrow the tracks now."""

        return sum(self._set(key) for key in self.shown) + sum(
            bool(editor.value.text().strip()) for editor, _row in self.field_rows
        )

    def sentences(self) -> tuple[str, ...]:
        return (
            *(self.rows[key].words for key in self.shown),
            *(row.words for _editor, row in self.field_rows),
        )

    # Changing the list ----------------------------------------------------------------------

    def add_rule(self, key: str) -> None:
        """Give a single rule its row and open it, ready for its value."""

        self.rows[key].show()
        self.open_row(self.rows[key], keep=True)
        self._focus(self.rows[key])
        self._edited()

    def add_field_rule(self, field: PlaylistField) -> None:
        if len(self.field_rows) < MAX_FIELD_RULES:
            row = self._append_field(field)
            self.open_row(row, keep=True)
            self._focus(row)

    def _append_field(
        self, field: PlaylistField, rule: PlaylistMetadataRule | None = None
    ) -> RuleRow:
        editor = FieldRule(field, rule)
        if field in TEXT_FIELDS:
            picker = Suggestions(editor.value, field)
            if field in self._available:
                index = LibraryIndex()
                index.counts(field, self._available[field])
                picker.use(index)
            else:
                LoadOnFocus(editor.value, "rule:" + field, picker.use, lambda: self.music_folder)
        editor.changed.connect(self._edited)
        row = RuleRow(field, editor, editor.describe, self)
        row.opened.connect(lambda: self.open_row(row))
        row.removed.connect(lambda: self._remove_field(row))
        self.field_rows.append((editor, row))
        self._list.insertWidget(self._list.count() - 1, row)
        self._show()
        return row

    def remove_rule(self, key: str) -> None:
        """Take a single rule out of the recipe; its value goes with it."""

        self._loading, was = True, self._loading
        self._clear(key)
        self._loading = was
        self.rows[key].hide()
        self.rows[key].set_open(False)
        self._edited()
        self._after_removal()

    def _remove_field(self, row: RuleRow) -> None:
        self.field_rows = [entry for entry in self.field_rows if entry[1] is not row]
        self._list.removeWidget(row)
        row.hide()
        row.deleteLater()
        self._edited()
        self._after_removal()

    def _after_removal(self) -> None:
        # The button with the focus is gone: Add rule is the next thing to use.
        if self.isVisible():
            self.add_button.setFocus(Qt.FocusReason.OtherFocusReason)

    def _clear(self, key: str) -> None:
        if key == "bpm":
            self.bpm_variants.setChecked(False)
            for number in self.bpm:
                show_number(number, 0)
        elif key == "decade":
            self.decade.setCurrentIndex(0)
        elif key == "recently_fixed":
            self.days.setValue(30)
        else:
            self.pickers[key].setCurrentIndex(0)
            for field in self.ranges.get(key, ()):
                field.clear()

    def open_row(self, row: RuleRow, *, keep: bool = False) -> None:
        """Open one rule and close the others; a second click closes it again."""

        opens = keep or row.editor.isHidden()
        for other in (*self.rows.values(), *(entry[1] for entry in self.field_rows)):
            other.set_open(other is row and opens)
        self._show()

    @staticmethod
    def _focus(row: RuleRow) -> None:
        field = next(
            (
                child
                for child in row.editor.findChildren(QWidget)
                if child.focusPolicy() & Qt.FocusPolicy.TabFocus and not child.isHidden()
            ),
            row.sentence,
        )
        field.setFocus(Qt.FocusReason.OtherFocusReason)

    def _edited(self) -> None:
        if self._loading:
            return
        self._show()
        self.changed.emit()

    def _show(self) -> None:
        for axis, (row, range_note, no_band_note) in self._axis_parts.items():
            choice = self.pickers[axis].currentData()
            row.setVisible(choice == NUMERIC_RANGE)
            range_note.setVisible(choice == NUMERIC_RANGE)
            no_band_note.setVisible(choice == "Unknown")
        for entry in (*self.rows.values(), *(item[1] for item in self.field_rows)):
            entry.refresh()
        shown = self.shown
        self.empty_note.setVisible(not shown and not self.field_rows)
        for key, action in self.actions_by_key.items():
            action.setEnabled(key not in shown)
        full = len(self.field_rows) >= MAX_FIELD_RULES
        self.field_menu.setEnabled(not full)
        self.field_menu.setToolTip(words.PLEX_PLAYLISTS_RULE_LIMIT() if full else "")

    # What the page gives and takes ----------------------------------------------------------

    @property
    def incomplete(self) -> str:
        for key in self.shown:
            if key in {"bpm", "recently_fixed"}:
                continue
            picker = self.decade if key == "decade" else self.pickers[key]
            if picker.currentData() is None or picker.currentText() != picker.itemText(
                picker.currentIndex()
            ):
                return words.PLAYLIST_CHOOSE(field=_SINGLE[key]().lower())
        return ""

    def set_counts(self, counts: Mapping[str, dict[str, int]]) -> None:
        """Offer only values seen in this library. A typed search is never itself a rule."""
        self._loading = True
        self._available = counts
        # A draft can outlive a change of music library. Keep its text but replace the
        # suggestions and their counts, including when the new list is empty.
        for editor, _row in self.field_rows:
            suggestions = editor.value.completer()
            if isinstance(suggestions, Suggestions):
                index = LibraryIndex()
                index.counts(editor.field, counts.get(editor.field, {}))
                suggestions.use(index)
        for key, picker in {**self.pickers, "decade": self.decade}.items():
            kept = picker.currentData()
            available = counts.get(key, {})
            names = {
                tag_key(str(picker.itemData(i))): (
                    picker.itemText(i).split(" · ")[0],
                    picker.itemData(i),
                )
                for i in range(1, picker.count())
            }
            picker.clear()
            picker.addItem(words.RECIPE_EDITOR_ANY(), None)
            for value, count in available.items():
                label, data = names.get(tag_key(value), (value, value))
                if key == "decade":
                    label, data = words.RECIPE_PREVIEW_DECADE(year=value), int(value)
                picker.addItem(words.PLAYLIST_CHOICE(label=label, count=f"{count:,}"), data)
            if key in AXES:
                picker.addItem(words.RECIPE_EDITOR_NUMERIC(), NUMERIC_RANGE)
            if kept is not None:
                if key == "decade":
                    self._choose_decade(kept)
                else:
                    self._choose(picker, kept)
            if not picker.isEditable():
                picker.setEditable(True)
                picker.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
                picker.currentTextChanged.connect(self._edited)
                if completer := picker.completer():
                    completer.setFilterMode(Qt.MatchFlag.MatchContains)
                    completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self._loading = False
        self._show()

    def set_genres(self, names: Iterable[str]) -> None:
        """Offer the genre branches. The recipe may have named its genre before they loaded."""

        picker = self.pickers["genre_branch"]
        present = {tag_key(picker.itemData(index)) for index in range(1, picker.count())}
        for name in names:
            if tag_key(name) not in present:
                picker.addItem(name, name)

    def set_decades(self, decades: Iterable[int]) -> None:
        self._loading, was = True, self._loading
        kept = self.decade.currentData()
        self.decade.clear()
        self.decade.addItem(words.RECIPE_EDITOR_ANY(), None)
        for decade in decades:
            self.decade.addItem(words.RECIPE_PREVIEW_DECADE(year=str(decade)), decade)
        self._choose_decade(kept)
        self._loading = was

    def _choose_decade(self, decade: int | None) -> None:
        index = self.decade.findData(decade)
        if decade and index < 0:
            self.decade.addItem(words.RECIPE_PREVIEW_DECADE(year=str(decade)), decade)
            index = self.decade.count() - 1
        self.decade.setCurrentIndex(max(0, index))

    def set_rule(self, rule: Mapping[str, Any]) -> None:
        """Show a recipe's rules; nothing counts as an edit."""

        self._loading = True
        for _editor, row in tuple(self.field_rows):
            self._list.removeWidget(row)
            row.hide()
            row.deleteLater()
        self.field_rows = []
        for key in self.rows:
            self._clear(key)
        for key, picker in self.pickers.items():
            ranged = rule.get(f"{key}_range") if key in self.ranges else None
            self._choose(picker, NUMERIC_RANGE if ranged is not None else rule.get(key))
            if ranged is not None:
                for field, bound in zip(self.ranges[key], ("min", "max"), strict=True):
                    field.setText(str(ranged[bound]))
        self._choose_decade(rule.get("decade"))
        for number, key in zip(self.bpm, ("bpm_min", "bpm_max"), strict=True):
            show_number(number, float(rule.get(key) or 0))
        self.bpm_variants.setChecked(rule.get("bpm_variants") is True)
        self.days.setValue(rule.get("fixed_days") or 30)
        for key, row in self.rows.items():
            row.set_open(False)
            row.setVisible(
                bool(rule.get("recently_fixed")) if key == "recently_fixed" else self._set(key)
            )
        for value in rule.get("metadata") or ():
            parsed = PlaylistMetadataRule.model_validate(value)
            self._append_field(parsed.field, parsed)
        self._loading = False
        self._show()

    @staticmethod
    def _choose(picker: QComboBox, value: str | None) -> None:
        index = 0
        if value:
            index = next(
                (
                    item
                    for item in range(1, picker.count())
                    if tag_key(picker.itemData(item)) == tag_key(value)
                ),
                -1,
            )
            if index < 0:
                picker.addItem(value, value)
                index = picker.count() - 1
        picker.setCurrentIndex(index)

    def rule(self) -> Document:
        """The rules as the recipe stores them. A value that can't be used raises ValueError
        with the words for the page."""

        shown = self.shown
        result: Document = {
            key: picker.currentData()
            for key, picker in self.pickers.items()
            if key in shown and picker.currentData() not in {None, NUMERIC_RANGE}
        }
        for number, key in zip(self.bpm, ("bpm_min", "bpm_max"), strict=True):
            if "bpm" in shown and number.value():
                result[key] = number.value()
        if self.bpm_variants.isChecked() and ("bpm_min" in result or "bpm_max" in result):
            result["bpm_variants"] = True
        if result.get("bpm_min", 0) > result.get("bpm_max", 999):
            raise ValueError(words.PLEX_PLAYLISTS_BPM_ORDER())
        result["decade"] = self.decade.currentData() if "decade" in shown else None
        result["recently_fixed"] = "recently_fixed" in shown
        result["fixed_days"] = self.days.value()
        for axis, (minimum, maximum) in self.ranges.items():
            if axis not in shown or self.pickers[axis].currentData() != NUMERIC_RANGE:
                continue
            try:
                bounds = PlaylistAxisRange(min=float(minimum.text()), max=float(maximum.text()))
            except (OverflowError, ValueError) as error:
                name = AXES[axis]() if viewing_draft() else axis
                raise ValueError(words.RECIPE_PREVIEW_BOUNDS(axis=name)) from error
            result[f"{axis}_range"] = bounds.model_dump(mode="json")
        fields = [editor.rule() for editor, _row in self.field_rows]
        if fields:
            result["metadata"] = fields
        return result


__all__ = [
    "AXES",
    "FIELD_NAMES",
    "MAX_FIELD_RULES",
    "NUMERIC_RANGE",
    "FieldRule",
    "PlaylistRules",
    "RuleRow",
    "field_label",
]
