"""Settings > Audio and formats > Sound workshop: lossless files from lossy songs, new songs."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any, Final

from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QWidget,
)

from beatneat.config import UserSettings
from beatneat.ui.settings_workspace import set_search_terms

ROWS: Final = {
    "sound_lossy_source_bits": ("FLAC from lossy songs", "soundLossySourceBitsComboBox"),
    "sound_new_songs": ("Recipe on new songs", "soundNewSongsComboBox"),
    "sound_new_songs_recipe": ("Recipe for new songs", "soundNewSongsRecipeComboBox"),
    "sound_new_songs_folder": ("Folder for copies of new songs", "soundNewSongsFolderEdit"),
}
_BITS: Final = (("16 bit · Recommended", 16), ("24 bit", 24))
_NEW_SONGS: Final = (
    ("No · Recommended", "no"),
    ("Only copies in another folder", "copies"),
    ("Also in the Library", "library"),
)
_NO_RECIPE: Final = "No recipe chosen"


class _RecipeBox(QComboBox):
    """Asks for the saved recipes again each time it opens."""

    opens = Signal()

    def showPopup(self) -> None:
        self.opens.emit()
        super().showPopup()


class SoundSettingsGroup:
    """Build, load and read the four rows. ``saved``: the id and name of each saved recipe."""

    def __init__(
        self,
        settings: UserSettings,
        saved: Callable[[], Sequence[tuple[str, str]]] | None = None,
    ) -> None:
        self.bits = QComboBox()
        for label, bits in _BITS:
            self.bits.addItem(label, bits)
        self.new_songs = QComboBox()
        for label, choice in _NEW_SONGS:
            self.new_songs.addItem(label, choice)
        self.recipe = _RecipeBox()
        self.folder = QLineEdit()
        self.folder.setPlaceholderText("For example D:\\Phone")
        self.folder.setClearButtonEnabled(True)
        self.browse = QPushButton("Browse…")
        self.browse.setObjectName("browseSoundNewSongsFolderButton")
        self.browse.setAccessibleName("Choose the folder for copies of new songs")
        self.browse.clicked.connect(self._choose_folder)
        self._folder_row = QWidget()
        layout = QHBoxLayout(self._folder_row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(self.folder, 1)
        layout.addWidget(self.browse)
        for name, widget in self.field_widgets().items():
            label, object_name = ROWS[name]
            widget.setObjectName(object_name)
            widget.setAccessibleName(label)
            set_search_terms(widget, "sound workshop", "recipe", "copies", "mp3", "bit depth")
        self.new_songs.currentIndexChanged.connect(self._follow_choice)
        self._saved = saved
        self._recipes: tuple[tuple[str, str], ...] = () if saved is None else tuple(saved())
        self.recipe.opens.connect(self._read_recipes)
        self.set_values(settings)

    def set_recipes(self, recipes: Sequence[tuple[str, str]]) -> None:
        """Offer the saved recipes, each with its id and name. The choice stays as it is."""

        self._recipes = tuple(recipes)
        with QSignalBlocker(self.recipe):
            self._list_recipes(self.recipe.currentData() or "")

    def _read_recipes(self) -> None:
        if self._saved is not None:
            self.set_recipes(self._saved())

    def add_rows(self, form: QFormLayout) -> None:
        for name, widget in self.field_widgets().items():
            form.addRow(ROWS[name][0], self._folder_row if widget is self.folder else widget)

    def set_values(self, settings: UserSettings) -> None:
        self.bits.setCurrentIndex(max(self.bits.findData(settings.sound_lossy_source_bits), 0))
        self.new_songs.setCurrentIndex(max(self.new_songs.findData(settings.sound_new_songs), 0))
        self._list_recipes(settings.sound_new_songs_recipe)
        self.folder.setText(settings.sound_new_songs_folder)
        self._follow_choice()

    def values(self) -> dict[str, Any]:
        return {
            "sound_lossy_source_bits": self.bits.currentData(),
            "sound_new_songs": self.new_songs.currentData(),
            "sound_new_songs_recipe": self.recipe.currentData() or "",
            "sound_new_songs_folder": self.folder.text().strip(),
        }

    def field_widgets(self) -> dict[str, QWidget]:
        return {
            "sound_lossy_source_bits": self.bits,
            "sound_new_songs": self.new_songs,
            "sound_new_songs_recipe": self.recipe,
            "sound_new_songs_folder": self.folder,
        }

    def _list_recipes(self, chosen: str) -> None:
        self.recipe.clear()
        self.recipe.addItem(_NO_RECIPE, "")
        for recipe_id, name in self._recipes:
            self.recipe.addItem(name, recipe_id)
        if chosen and self.recipe.findData(chosen) < 0:
            # Kept, so that saving another setting never loses the choice.
            self.recipe.addItem("The recipe chosen before", chosen)
        self.recipe.setCurrentIndex(max(self.recipe.findData(chosen), 0))

    def _follow_choice(self) -> None:
        choice = self.new_songs.currentData()
        self.recipe.setEnabled(choice != "no")
        self.folder.setEnabled(choice == "copies")
        self.browse.setEnabled(choice == "copies")

    def _choose_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self._folder_row.window(),
            "Choose the folder for copies of new songs",
            self.folder.text().strip(),
        )
        if chosen:
            self.folder.setText(chosen)
