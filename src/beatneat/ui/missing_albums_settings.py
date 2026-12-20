"""Settings rows of the Missing albums report (0.8.61): Settings > Identification and research >
Research.

* Missing albums: release types (``missing_albums_types``): which types a run lists by default;
* Missing albums: official releases only (``missing_albums_official_only``);
* Missing albums: count a title match (``missing_albums_title_match``): an unmatched album
  counts as the release group of the same normalized title.

The rows are built on the providers form; ``ui/settings_layout.py`` places them. Each row's
tooltip, info button and search text come from its settings-reference summary and its
informational (``ui/setting_details/missing_albums.py``).
"""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QWidget

from beatneat.config import UserSettings
from beatneat.ui.settings_workspace import set_search_terms
from beatneat.ui.wrapping_check_box import WrappingCheckBox

TYPE_CHOICES: Final[tuple[tuple[str, str], ...]] = (
    ("Albums and EPs · Recommended", "albums_and_eps"),
    ("Albums only", "albums"),
    ("Albums, EPs, live albums and compilations", "albums_eps_live_compilations"),
    ("Every release type", "all"),
)
ROW_LABELS: Final[dict[str, str]] = {
    "missing_albums_types": "Missing albums: release types",
    "missing_albums_official_only": "Missing albums: official releases only",
    "missing_albums_title_match": "Missing albums: count a title match",
}
_TERMS: Final = ("missing albums", "discography", "MusicBrainz", "release group")


class MissingAlbumsSettingsGroup:
    """Build, load and read the Missing albums rows."""

    def __init__(self, settings: UserSettings) -> None:
        types = QComboBox()
        for label, value in TYPE_CHOICES:
            types.addItem(label, value)
        types.setObjectName("missingAlbumsTypesComboBox")
        types.setAccessibleName("Release types the Missing albums report lists")
        set_search_terms(types, *_TERMS, "EP", "single", "live album", "compilation")
        official = WrappingCheckBox("List only release groups with an official release")
        official.setObjectName("missingAlbumsOfficialOnlyCheckBox")
        official.setAccessibleName("Missing albums: official releases only")
        set_search_terms(official, *_TERMS, "bootleg", "promotion", "official")
        title = WrappingCheckBox("Count an unmatched album of the same title as in the Library")
        title.setObjectName("missingAlbumsTitleMatchCheckBox")
        title.setAccessibleName("Missing albums: count a title match")
        set_search_terms(title, *_TERMS, "title", "unmatched", "not identified")
        self.controls: dict[str, QComboBox | QCheckBox] = {
            "missing_albums_types": types,
            "missing_albums_official_only": official,
            "missing_albums_title_match": title,
        }
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        for field, control in self.controls.items():
            form.addRow(ROW_LABELS[field], control)

    def set_values(self, settings: UserSettings) -> None:
        for field, control in self.controls.items():
            value = getattr(settings, field)
            if isinstance(control, QCheckBox):
                control.setChecked(bool(value))
            else:
                control.setCurrentIndex(max(control.findData(value), 0))

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {
            field: control.isChecked()
            if isinstance(control, QCheckBox)
            else str(control.currentData())
            for field, control in self.controls.items()
        }

    def field_widgets(self) -> dict[str, QWidget]:
        return dict(self.controls)


__all__ = ["ROW_LABELS", "TYPE_CHOICES", "MissingAlbumsSettingsGroup"]
