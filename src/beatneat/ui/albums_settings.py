"""Settings rows of the Albums view: Settings > Covers and art > Albums view.

* Albums view: small cover (``albums_small_cover_min_pixels``): the short side under which an
  album's cover is Small cover;
* Albums view: live shows (``albums_live_show_detection``): how a live show is told;
* Mixed covers: main cover (``mixed_covers_main_cover``, 0.8.17): which picture Use the
  album's main cover writes to a Mixed covers album's odd tracks;
* Mixed covers: compilation albums (``mixed_covers_compilations``): whether a compilation album
  is left out of Mixed covers and its fix (ruling (ar));
* Mixed covers: ties (``mixed_covers_ties``, 0.8.19): whether an album whose pictures tie
  is offered for the user to pick its main cover in the pre-review.

The rows are built on the artwork form; ``ui/settings_layout.py`` places them. Each row's
tooltip, info button and search text come from its settings-reference summary and its
informational (``ui/setting_details/albums_view.py``).
"""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtWidgets import QComboBox, QFormLayout, QSpinBox, QWidget

from beatneat.config import UserSettings
from beatneat.ui.album_choice_settings import _Row
from beatneat.ui.settings_workspace import set_search_terms

ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "albums_small_cover_min_pixels",
        "Albums view: small cover",
        "albumsSmallCoverMinPixelsSpinBox",
        "Short side under which the Albums view calls an album's cover small",
        minimum=50,
        maximum=3000,
        suffix=" px",
        terms=("Small cover", "low resolution", "Albums", "thumbnail", "cover size"),
    ),
    _Row(
        "albums_live_show_detection",
        "Albums view: live shows",
        "albumsLiveShowDetectionComboBox",
        "How the Albums view tells a live show, whose poster is never flagged for its shape",
        (
            ("Genre Live Performance · Recommended", "genre"),
            ("Date and venue in the title", "title_pattern"),
            ("Either of the two", "either"),
            ("Off", "off"),
        ),
        terms=("live show", "bootleg", "poster", "Live Performance", "venue", "concert"),
    ),
    _Row(
        "mixed_covers_main_cover",
        "Mixed covers: main cover",
        "mixedCoversMainCoverComboBox",
        "Which picture Use the album's main cover writes to a Mixed covers album's odd tracks",
        (
            ("The picture most tracks carry · Recommended", "most_tracks"),
            ("The picture of the album's main folder", "album_folder"),
        ),
        terms=("Mixed covers", "main cover", "odd tracks", "album folder", "different pictures"),
    ),
    _Row(
        "mixed_covers_compilations",
        "Mixed covers: compilation albums",
        "mixedCoversCompilationsComboBox",
        "Whether compilation albums are left out of Mixed covers and its fix",
        (
            ("Leave them alone · Recommended", "leave"),
            ("Include them", "include"),
        ),
        terms=("Mixed covers", "compilation", "Various Artists", "per-track covers"),
    ),
    _Row(
        "mixed_covers_ties",
        "Mixed covers: ties",
        "mixedCoversTiesComboBox",
        "Whether an album whose most common pictures tie is offered for you to pick its cover",
        (
            ("Let me pick in the pre-review · Recommended", "ask"),
            ("Leave tied albums alone", "leave"),
        ),
        terms=("Mixed covers", "tie", "tied pictures", "main cover", "choose", "pick"),
    ),
)
ROW_LABELS: Final[dict[str, str]] = {row.field: row.label for row in ROWS}


class AlbumsSettingsGroup:
    """Build, load and read the Albums view's rows."""

    def __init__(self, settings: UserSettings) -> None:
        self.controls: dict[str, QComboBox | QSpinBox] = {}
        for row in ROWS:
            control: QComboBox | QSpinBox
            if row.choices:
                combo = QComboBox()
                for label, value in row.choices:
                    combo.addItem(label, value)
                control = combo
            else:
                spin = QSpinBox()
                spin.setRange(row.minimum, row.maximum)
                spin.setSuffix(row.suffix)
                spin.setSingleStep(50)
                control = spin
            control.setObjectName(row.object_name)
            control.setAccessibleName(row.accessible)
            set_search_terms(control, *row.terms)
            self.controls[row.field] = control
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        for row in ROWS:
            form.addRow(row.label, self.controls[row.field])

    def set_values(self, settings: UserSettings) -> None:
        for field, control in self.controls.items():
            value = getattr(settings, field)
            if isinstance(control, QSpinBox):
                control.setValue(int(value))
            else:
                control.setCurrentIndex(max(control.findData(value), 0))

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {
            field: int(control.value())
            if isinstance(control, QSpinBox)
            else str(control.currentData())
            for field, control in self.controls.items()
        }

    def field_widgets(self) -> dict[str, QWidget]:
        return dict(self.controls)


__all__ = ["ROWS", "ROW_LABELS", "AlbumsSettingsGroup"]
