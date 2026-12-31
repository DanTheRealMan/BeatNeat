"""The recipe of **Format conversion**: ready-made ones, the sentence, and three cards (0.9.10).

:class:`RecipePanel` shows what a person converts, into what, and where the new files go. The
sentence above the cards says the same in words and follows every choice. The choices that few
people need stand behind **More options** of their card.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from beatneat.automation.format_conversion_operations import (
    CONVERSION_PILOT_SIZE,
    CONVERSION_PILOT_THRESHOLD,
)
from beatneat.config import UserSettings
from beatneat.messages import Message, display_locale, display_number, viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.format_conversion_recipe import (
    LOCATIONS,
    NEEDS_FOLDER,
    TARGETS,
    Counts,
    Place,
    Recipe,
    Scope,
    Sentence,
    kinds_in,
    offers_pilot,
    presets,
    sentence,
    to_convert,
)
from beatneat.ui.tool_chips import CountChip, CountChips
from beatneat.ui.wrapping_check_box import WrappingCheckBox
from beatneat.ui.wrapping_row import EqualColumnsLayout, WrappingRowLayout

OWN: Final = "own"
_RECIPES: Final = {
    "wav": (words.CONVERT_RECIPE_WAV, words.CONVERT_RECIPE_WAV_TIP),
    "alac": (words.CONVERT_RECIPE_ALAC, words.CONVERT_RECIPE_ALAC_TIP),
    "mp3": (words.CONVERT_RECIPE_MP3, words.CONVERT_RECIPE_MP3_TIP),
    OWN: (words.CONVERT_RECIPE_OWN, words.CONVERT_RECIPE_OWN_TIP),
}
_SCOPES: Final = (
    (words.TOOL_MEASURE_LIBRARY, "library"),
    (words.TOOL_MEASURE_SELECTED, "paths"),
    (words.TOOL_MEASURE_ALBUM, "album"),
    (words.TOOL_MEASURE_FOLDER, "folder"),
)
_NOTES: Final = {
    "beside": words.CONVERT_NOTE_BESIDE,
    "mirror_tree": words.CONVERT_NOTE_MIRROR,
    "replace": words.CONVERT_NOTE_REPLACE,
    "export_only": words.CONVERT_NOTE_EXPORT,
}
# The quality box's lowest value, shown as "Default quality", its highest and its decimals, by
# format: FLAC takes 0 to 8, AAC 0.1 to 5, Ogg Vorbis -1 to 10.
_QUALITY: Final = {"flac": (-1.0, 8.0, 0), "aac": (0.0, 5.0, 1), "ogg_vorbis": (-1.1, 10.0, 1)}
# Kinds that an older scan did not list: the Library's folders are looked through for them.
_LOOKED_FOR: Final = frozenset({"wav", "shn"})


def _label(name: str, text: str = "") -> QLabel:
    label = QLabel(text)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def _combo(name: str, choices: Sequence[tuple[str | Message, Any]]) -> QComboBox:
    box = QComboBox()
    box.setAccessibleName(name)
    box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    box.setMinimumContentsLength(12)
    for text, value in choices:
        box.addItem(text() if isinstance(text, Message) else text, value)
    return box


def _edit(name: str) -> QLineEdit:
    edit = QLineEdit()
    edit.setAccessibleName(name)
    edit.setClearButtonEnabled(True)
    return edit


def _spin(name: str, maximum: int, default: str, suffix: str) -> QSpinBox:
    box = QSpinBox()
    if viewing_draft():
        box.setLocale(display_locale())
    box.setAccessibleName(name)
    box.setRange(0, maximum)
    box.setSpecialValueText(default)
    box.setSuffix(suffix)
    return box


class _Named(QWidget):
    """A field with its name above it."""

    def __init__(self, name: str, *fields: QWidget) -> None:
        super().__init__()
        self.setObjectName("toolPageScope")
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)
        self.label = _label("toolPageScopeNote", name)
        self.label.setBuddy(fields[0])
        column.addWidget(self.label)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        for field in fields:
            row.addWidget(field, 0 if isinstance(field, QPushButton) else 1)
        column.addLayout(row)


class _Folder(_Named):
    """A folder to type or to browse for."""

    def __init__(self, name: str, browse_name: str) -> None:
        self.edit = _edit(name)
        browse = QPushButton(words.AUDIO_LEVEL_BROWSE())
        browse.setProperty("actionIcon", "none")
        browse.setAccessibleName(browse_name)
        super().__init__(name, self.edit, browse)
        browse.clicked.connect(self._browse)

    def _browse(self) -> None:
        name = self.edit.accessibleName()
        folder = QFileDialog.getExistingDirectory(self, name, self.edit.text())
        if folder:
            self.edit.setText(str(Path(folder)))
            self.edit.editingFinished.emit()


class _Card(QFrame):
    def __init__(self, title: str) -> None:
        super().__init__()
        self.setObjectName("toolPageScopeCard")
        self.setAccessibleName(title)
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(12, 10, 12, 10)
        self.column.setSpacing(8)
        self.column.addWidget(_label("toolPageHeadline", title))
        self._extras: QWidget | None = None

    def add(self, *widgets: QWidget) -> None:
        for widget in widgets:
            self.column.addWidget(widget)

    def add_more(self, *widgets: QWidget) -> None:
        """The choices few people need, behind a button."""

        self.more_button = QPushButton(words.CONVERT_MORE())
        self.more_button.setProperty("kind", "quiet")
        self.more_button.setProperty("actionIcon", "none")
        self.more_button.setCheckable(True)
        self.more_button.setAccessibleName(f"{self.accessibleName()}: {words.CONVERT_MORE()}")
        extras = QWidget()
        extras.setObjectName("toolPageScope")
        column = QVBoxLayout(extras)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        for widget in widgets:
            column.addWidget(widget)
        extras.hide()
        self.more_button.toggled.connect(extras.setVisible)
        self.column.addWidget(self.more_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.column.addWidget(extras)

    def finish(self) -> None:
        self.column.addStretch(1)


class KindChips(QWidget):
    """The kinds of files of the choice with their numbers; any of them can be on."""

    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("toolPageChips")
        self.setAccessibleName(words.CONVERT_KINDS())
        self.buttons: dict[str, QPushButton] = {}
        self._row = WrappingRowLayout(self)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(6)

    def show_kinds(self, counts: Mapping[str, int | None], chosen: Collection[str] | None) -> None:
        """One chip for each kind, the largest first; ``chosen`` None is every kind."""

        order = sorted(counts, key=lambda kind: (-(counts[kind] or 0), kind))
        if order != list(self.buttons):
            for button in self.buttons.values():
                self._row.removeWidget(button)
                button.hide()
                button.setParent(None)
                button.deleteLater()
            self.buttons = {}
            for kind in order:
                button = QPushButton()
                button.setObjectName("toolPageChip")
                button.setProperty("actionIcon", "none")
                button.setCheckable(True)
                button.setToolTip(words.CONVERT_KIND_TIP(kind=kind.upper()))
                button.clicked.connect(self.changed)
                self._row.addWidget(button)
                self.buttons[kind] = button
        for kind, button in self.buttons.items():
            count, name = counts[kind], kind.upper()
            button.setText(name if count is None else f"{name}  {display_number(count)}")
            button.setAccessibleName(
                name if count is None else words.TOOL_PAGE_CHIP_COUNT(name=name, n=count)
            )
            button.setChecked(chosen is None or kind in chosen)
        self.setVisible(bool(self.buttons))

    def chosen(self) -> frozenset[str]:
        return frozenset(kind for kind, button in self.buttons.items() if button.isChecked())

    def every(self) -> bool:
        return all(button.isChecked() for button in self.buttons.values())


class WhatCard(_Card):
    """What is converted: where the files are and which kinds of them."""

    scope_changed = Signal()

    def __init__(self) -> None:
        super().__init__(words.CONVERT_WHAT())
        self.scope_kind = _combo(words.AUDIO_CONVERT_SCOPE(), _SCOPES)
        self.scope_kind.currentIndexChanged.connect(self._scope_chosen)
        self.album = _edit(words.AUDIO_LEVEL_ALBUM_TITLE())
        self.album_artist = _edit(words.AUDIO_LEVEL_ARTIST_OPTIONAL())
        self._album = _Named(words.AUDIO_LEVEL_ALBUM_TITLE(), self.album)
        self._artist = _Named(words.AUDIO_LEVEL_ARTIST_OPTIONAL(), self.album_artist)
        self._folder = _Folder(words.AUDIO_LEVEL_SOURCE(), words.AUDIO_LEVEL_BROWSE_SOURCE())
        self.folder = self._folder.edit
        for edit in (self.album, self.album_artist, self.folder):
            # A count starts when the person is done typing, not at every letter.
            edit.editingFinished.connect(self.scope_changed)
        self.kinds = KindChips()
        self.count_label = _label("toolPageScopeNote")
        self.add(
            self.scope_kind, self._album, self._artist, self._folder, self.kinds, self.count_label
        )
        self.finish()
        self._show_fields()

    def _scope_chosen(self) -> None:
        self._show_fields()
        self.scope_changed.emit()

    def _show_fields(self) -> None:
        kind = self.scope_kind.currentData()
        self._album.setVisible(kind == "album")
        self._artist.setVisible(kind == "album")
        self._folder.setVisible(kind == "folder")


class IntoCard(_Card):
    """The new format, its quality, and behind More options what few people change."""

    changed = Signal()

    def __init__(self) -> None:
        super().__init__(words.CONVERT_INTO())
        self.target = _combo(words.AUDIO_CONVERT_TARGET_FORMAT(), TARGETS)
        self.preset = _combo(
            words.AUDIO_CONVERT_MP3_QUALITY(),
            (
                (words.CONVERT_V2, "v2"),
                (words.CONVERT_V0, "v0"),
                (words.CONVERT_320, "cbr_320"),
            ),
        )
        self.quality = QDoubleSpinBox()
        if viewing_draft():
            self.quality.setLocale(display_locale())
        self.quality.setSpecialValueText(words.AUDIO_CONVERT_DEFAULT_QUALITY())
        self.bitrate = _spin(
            words.AUDIO_CONVERT_BITRATE(), 512, words.AUDIO_CONVERT_DEFAULT_BITRATE(), " kbps"
        )
        self.rate = _spin(
            words.AUDIO_CONVERT_RATE(), 384_000, words.AUDIO_CONVERT_KEEP_RATE(), " Hz"
        )
        self.bits = _combo(
            words.AUDIO_CONVERT_DEPTH(),
            (
                (words.AUDIO_CONVERT_KEEP_DEPTH(), None),
                *((words.AUDIO_CONVERT_BITS(n=bits), bits) for bits in (8, 16, 24, 32)),
            ),
        )
        self._preset = _Named(words.AUDIO_CONVERT_PRESET(), self.preset)
        self._quality = _Named(words.CONVERT_QUALITY(), self.quality)
        self._bitrate = _Named(words.AUDIO_CONVERT_BITRATE(), self.bitrate)
        self.note = _label("toolPageScopeNote")
        self.matching_note = _label("toolPageScopeNote", words.CONVERT_MATCHING_NOTE())
        self.convert_matching = WrappingCheckBox(words.CONVERT_MATCHING())
        self.convert_matching.setMinimumHeight(24)
        self.convert_matching.setAccessibleDescription(words.CONVERT_MATCHING_NOTE())
        self.convert_matching.toggled.connect(self.changed)
        self.add(
            self.target,
            self._preset,
            self._quality,
            self._bitrate,
            self.note,
            self.matching_note,
            self.convert_matching,
        )
        self.add_more(
            _Named(words.AUDIO_CONVERT_RATE(), self.rate),
            _Named(words.AUDIO_CONVERT_DEPTH(), self.bits),
        )
        self.finish()
        self.target.currentIndexChanged.connect(self._target_chosen)
        for box in (self.preset, self.bits):
            box.currentIndexChanged.connect(self.changed)
        for number in (self.quality, self.bitrate, self.rate):
            number.valueChanged.connect(self.changed)
        self._show_fields()

    def _target_chosen(self) -> None:
        self._show_fields()
        self.changed.emit()

    def _show_fields(self) -> None:
        target = self.target.currentData()
        with QSignalBlocker(self.quality):
            lowest, highest, decimals = _QUALITY.get(target, (-1.0, 10.0, 0))
            self.quality.setDecimals(decimals)
            # The lowest value is "Default quality"; every other one the format takes.
            self.quality.setRange(lowest, highest)
            self.quality.setValue(lowest)
        name = words.CONVERT_FLAC_LEVEL() if target == "flac" else words.CONVERT_QUALITY()
        self._quality.label.setText(name)
        self.quality.setAccessibleName(name)
        self._preset.setVisible(target == "mp3")
        self._quality.setVisible(target in _QUALITY)
        self._bitrate.setVisible(target in {"aac", "opus"})


class WhereCard(_Card):
    """Where the new files go and what becomes of the originals."""

    changed = Signal()

    def __init__(self) -> None:
        super().__init__(words.CONVERT_WHERE())
        self.location = _combo(words.AUDIO_CONVERT_LOCATION(), LOCATIONS)
        self.note = _label("toolPageScopeNote")
        self._output = _Folder(words.AUDIO_CONVERT_OUTPUT(), words.AUDIO_CONVERT_BROWSE())
        self.output = self._output.edit
        self.by_album = WrappingCheckBox(words.AUDIO_CONVERT_GROUP())
        self.by_album.setAccessibleName(words.AUDIO_CONVERT_GROUP_ACCESS())
        self.pilot_first = WrappingCheckBox(words.AUDIO_CONVERT_PILOT(n=CONVERSION_PILOT_SIZE))
        self.pilot_first.setToolTip(words.AUDIO_CONVERT_PILOT_TIP())
        for box in (self.by_album, self.pilot_first):
            box.setMinimumHeight(24)
        self.cover_cap = _spin(
            words.AUDIO_CONVERT_COVER(), 10_000, words.AUDIO_CONVERT_KEEP_SIZE(), " px"
        )
        self.add(self.location, self.note, self._output, self.by_album, self.pilot_first)
        self.add_more(_Named(words.AUDIO_CONVERT_COVER(), self.cover_cap))
        self.finish()
        self.location.currentIndexChanged.connect(self.changed)
        self.output.textChanged.connect(self.changed)
        for box in (self.by_album, self.pilot_first):
            box.toggled.connect(self.changed)
        self.cover_cap.valueChanged.connect(self.changed)

    def show_fields(self, *, follow: bool, pilot: bool) -> None:
        """``follow``: playlists follow a replaced file; ``pilot``: a first part is offered."""

        location = self.location.currentData()
        note = _NOTES[location]()
        if location == "replace" and follow:
            note = f"{note} {words.CONVERT_NOTE_FOLLOW()}"
        self.note.setText(note)
        self._output.setVisible(location in NEEDS_FOLDER)
        self.by_album.setVisible(location == "export_only")
        self.pilot_first.setVisible(pilot)


class RecipePanel(QWidget):
    """The ready-made recipes, the sentence and the cards. ``changed`` follows every choice, and
    ``scope_changed`` the ones that ask for a new count of the files."""

    changed = Signal()
    scope_changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("toolPageScope")
        self._presets: dict[str, Recipe] = {}
        self._selected: tuple[Path, ...] = ()
        self._selection = 0
        self._flac_level = 8
        self._follow = True
        # The files of the scope by extension; None while nobody knows.
        self.counts: Counts | None = None
        # The person chose My own recipe: it stays chosen, whatever the cards say.
        self._own = False
        self._kinds: frozenset[str] | None = None
        # The chips a person switched, which stay to be switched back.
        self._kept: frozenset[str] = frozenset()
        self._filling = False

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(10)
        start = QWidget()
        start.setObjectName("toolPageScope")
        line = WrappingRowLayout(start)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(8)
        line.addWidget(_label("toolPageNote", words.CONVERT_START_FROM()))
        self.recipes = CountChips()
        self.recipes.setAccessibleName(words.CONVERT_START_FROM())
        self.recipes.chosen.connect(self._preset_chosen)
        line.addWidget(self.recipes)
        column.addWidget(start)
        self.sentence = _label("toolPageSentence")
        self.sentence.setTextFormat(Qt.TextFormat.RichText)
        self.sentence.setProperty("typeStyle", "heading")
        column.addWidget(self.sentence)
        cards = QWidget()
        cards.setObjectName("toolPageScopeCards")
        row = EqualColumnsLayout(cards, minimum=230)
        row.setSpacing(8)
        self.what, self.into, self.where = WhatCard(), IntoCard(), WhereCard()
        for card in (self.what, self.into, self.where):
            row.addWidget(card)
        column.addWidget(cards)
        self.change_button = QPushButton(words.CONVERT_CHANGE())
        self.change_button.clicked.connect(lambda: self.collapse(False))
        self.change_button.setMinimumHeight(24)
        self.change_button.hide()
        column.addWidget(self.change_button)
        self.choices = (start, self.sentence, cards)
        self.what.scope_changed.connect(self._scope_changed)
        for edit in (self.what.folder, self.what.album, self.what.album_artist):
            edit.textEdited.connect(self._typing)
        self.what.kinds.changed.connect(self._kinds_chosen)
        self.into.changed.connect(self._choice_made)
        self.where.changed.connect(self._choice_made)
        self._choice_made()

    # What it says -----------------------------------------------------------------------------

    def collapse(self, closed: bool) -> None:
        for part in self.choices:
            part.setVisible(not closed)
        self.change_button.setVisible(closed)
        if not closed and self.isVisible():
            self.what.scope_kind.setFocus()

    def recipe(self) -> Recipe:
        into, where = self.into, self.where
        target = into.target.currentData()
        quality = into.quality.value()
        return Recipe(
            self._kinds,
            target,
            quality if target in _QUALITY and quality > into.quality.minimum() else None,
            into.preset.currentData() if target == "mp3" else "v2",
            into.bitrate.value() if target in {"aac", "opus"} else 0,
            into.rate.value(),
            into.bits.currentData(),
            where.location.currentData(),
            where.by_album.isChecked() and where.location.currentData() == "export_only",
            into.convert_matching.isChecked() and where.location.currentData() != "beside",
        )

    def scope(self) -> Scope:
        what = self.what
        return Scope(
            what.scope_kind.currentData(),
            self._selected,
            what.album.text().strip(),
            what.album_artist.text().strip(),
            what.folder.text().strip(),
            self._selection,
        )

    def place(self) -> Place:
        where = self.where
        return Place(
            where.output.text().strip(), where.cover_cap.value(), where.pilot_first.isChecked()
        )

    def count(self) -> int | None:
        """How many files the recipe converts, as far as names tell; None: not known."""

        if self.counts is None:
            return None
        recipe = self.recipe()
        count = to_convert(recipe, self.counts)
        looked_for = recipe.kinds is None or bool(recipe.kinds & _LOOKED_FOR)
        # The plan still finds the files that an older scan did not list.
        return None if not count and looked_for and self._from_scan() else count

    def _from_scan(self) -> bool:
        return bool(self.what.scope_kind.currentData() == "library")

    # What it is told --------------------------------------------------------------------------

    def set_up(self, selected: Sequence[Path], count: int, settings: UserSettings) -> None:
        """For a new selection of tracks: what the settings say, and the recipe to start from."""

        self.collapse(False)
        self._presets = presets(settings)
        self._flac_level = settings.flac_compression_level
        self._follow = settings.playlist_files_follow_changes
        self._selected, self._selection = tuple(selected), count
        self._own = False
        self._filling = True
        try:
            self.recipes.set_chips(
                [
                    CountChip(name, _RECIPES[name][0](), _RECIPES[name][1]())
                    for name in (*self._presets, OWN)
                ]
            )
            self.what.scope_kind.setCurrentIndex(
                self.what.scope_kind.findData("paths" if count else "library")
            )
            self.where.cover_cap.setValue(settings.conversion_cover_max_dimension)
            self.where.pilot_first.setChecked(settings.tools_write_pilot_first)
            start = Recipe(
                location=settings.conversion_location,
                by_album=settings.conversion_export_by_album
                and settings.conversion_location == "export_only",
            )
            # Without a selection the page starts with a recipe that says what it is for.
            self._fill(start if count else self._presets.get("wav", start))
        finally:
            self._filling = False
        self._scope_changed()

    def show_counts(self, counts: Counts | None, text: str) -> None:
        """How many files of each extension the scope holds, and a line about that."""

        self.counts = counts
        self.what.count_label.setText(text)
        self._choice_made()

    # What was chosen --------------------------------------------------------------------------

    def _fill(self, recipe: Recipe) -> None:
        into, where = self.into, self.where
        self._kinds = recipe.kinds
        into.target.setCurrentIndex(into.target.findData(recipe.target))
        into.preset.setCurrentIndex(into.preset.findData(recipe.preset))
        into.quality.setValue(into.quality.minimum() if recipe.quality is None else recipe.quality)
        into.bitrate.setValue(recipe.bitrate)
        into.convert_matching.setChecked(recipe.convert_matching)
        into.rate.setValue(recipe.rate)
        into.bits.setCurrentIndex(max(0, into.bits.findData(recipe.bits)))
        where.location.setCurrentIndex(where.location.findData(recipe.location))
        where.by_album.setChecked(recipe.by_album)

    def _preset_chosen(self, name: str) -> None:
        self._own = name == OWN
        self._kept = frozenset()
        recipe = self._presets.get(name)
        if recipe is not None:
            self._filling = True
            try:
                self._fill(recipe)
            finally:
                self._filling = False
        self._choice_made()

    def _kinds_chosen(self) -> None:
        chips = self.what.kinds
        # A chosen kind that this folder has no file of keeps its place in the recipe.
        chosen = chips.chosen() | ((self._kinds or frozenset()) - chips.buttons.keys())
        ready_made = any(chosen == preset.kinds for preset in self._presets.values())
        every = self.counts is not None and chips.every() and not ready_made
        self._kinds = None if every else chosen
        self._kept = frozenset(chips.buttons)
        self._choice_made()

    def _typing(self) -> None:
        # Enable Plan as soon as the input is complete. Count only on editingFinished.
        self.show_counts(None, "")

    def _scope_changed(self) -> None:
        self.counts, self._kept = None, frozenset()
        self._choice_made()
        if not self._filling:
            self.scope_changed.emit()

    def _choice_made(self) -> None:
        if self._filling:
            return
        self.refresh()
        self.changed.emit()

    # Showing it -------------------------------------------------------------------------------

    def refresh(self) -> None:
        recipe, scope, place = self.recipe(), self.scope(), self.place()
        self._show_preset(recipe)
        self._show_kinds()
        count = self.count()
        text = (
            words.CONVERT_SAME_SOUND()
            if recipe.lossless and not (recipe.rate or recipe.bits)
            else ""
            if recipe.lossless
            else words.CONVERT_SMALLER()
            if recipe.location == "replace"
            else words.CONVERT_COPY_LOSS()
        )
        self.into.note.setText(text)
        self.into.matching_note.setVisible(recipe.location != "beside")
        self.into.convert_matching.setVisible(recipe.location != "beside")
        self.into.note.setVisible(bool(text))
        self.where.show_fields(
            follow=self._follow,
            pilot=offers_pilot(recipe, scope)
            and count is not None
            and count > CONVERSION_PILOT_THRESHOLD,
        )
        self.show_sentence(sentence(recipe, scope, count, place.output, self._flac_level))

    def show_sentence(self, text: Sentence) -> None:
        self.sentence.setText(text.rich)
        self.sentence.setAccessibleName(text.plain)

    def _show_preset(self, recipe: Recipe) -> None:
        ready_made = {} if self._own else self._presets
        fits = next((name for name, preset in ready_made.items() if preset == recipe), OWN)
        button = self.recipes.buttons.get(fits)
        if button is not None and not button.isChecked():
            button.setChecked(True)

    def _show_kinds(self) -> None:
        counted = {} if self.counts is None else kinds_in(self.counts)
        shown: dict[str, int | None] = {kind: count for kind, count in counted.items()}
        for kind in (self._kinds or frozenset()) | self._kept:
            if kind in shown:
                continue
            unknown = self.counts is None or (self._from_scan() and kind in _LOOKED_FOR)
            if unknown or not counted:
                shown[kind] = None if unknown else 0
        self.what.kinds.show_kinds(shown, self._kinds)

    @property
    def flac_level(self) -> int:
        return self._flac_level


__all__ = ["OWN", "KindChips", "RecipePanel"]
