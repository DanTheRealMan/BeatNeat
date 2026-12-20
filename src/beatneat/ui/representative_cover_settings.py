"""Settings > Artwork: representative covers.

For tracks whose release has no original cover anywhere, artwork discovery can find an image
representative of the title, album or artist text (``artwork.discover_representative``,
Write a cover > Find a Representative Image). The rows:

* Representative covers: kinds (``representative_cover_kinds``): the act's own album, a photo of
  the act, an image of what the words name; checked kinds are searched in the list's order (Move
  Up / Move Down);
* Representative covers: generated text cover (``representative_cover_generated``);
* Representative covers: generated cover text (``representative_generated_cover_text``): the
  album and the artist, the artist alone or the album alone;
* Representative covers: Wikimedia licences (``representative_cover_license``);
* Representative covers in Full Auto (``full_auto_representative_covers``);
* Representative covers: film or TV tie-ins (``representative_cover_tie_in``): a tie-in cover of
  the act ranks after the act's other images, or the nearest in time comes first.

Each row's info button and search text come from its settings-reference row and its informational
(``ui/setting_details/representative_covers.py``).
"""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.config import UserSettings
from beatneat.domain.representative_cover import SEARCHED_KINDS
from beatneat.ui.settings_workspace import set_search_terms
from beatneat.ui.wrapping_check_box import WrappingCheckBox

KIND_NAMES: Final[dict[str, str]] = {
    "artist_album": "The act's own album closest in time",
    "artist_photo": "A photo of the act",
    "keyword_image": "A free image of what the words name (Wikimedia Commons)",
}
_CHOICES: Final[dict[str, tuple[tuple[str, str], ...]]] = {
    # 0.7.90.
    "representative_generated_cover_text": (
        ("The album and the artist · Recommended", "album_and_artist"),
        ("The artist alone (a cover an act's tracks share)", "artist_only"),
        ("The album alone", "album_only"),
    ),
    "representative_cover_license": (
        ("Every free licence · Recommended", "free"),
        ("Free, without share-alike", "free_no_share_alike"),
        ("Public domain and CC0 only", "public_domain"),
    ),
    "full_auto_representative_covers": (
        ("Only a reviewer's pin · Recommended", "pins_only"),
        ("Never in Full Auto", "never"),
        ("Automatically when no original exists", "automatic_when_none"),
    ),
    # 0.7.95: film or TV tie-ins.
    "representative_cover_tie_in": (
        ("After the act's other images · Recommended", "avoid_tie_in"),
        ("Nearest in time first", "nearest_first"),
    ),
}
ROW_LABELS: Final[dict[str, str]] = {
    "representative_cover_kinds": "Representative covers: kinds",
    "representative_cover_generated": "Representative covers: generated text cover",
    "artwork_show_posters_enabled": "Look for show posters",
    "representative_generated_cover_text": "Representative covers: generated cover text",
    "representative_cover_license": "Representative covers: Wikimedia licences",
    "full_auto_representative_covers": "Representative covers in Full Auto",
    "representative_cover_tie_in": "Representative covers: film or TV tie-ins",
}
_KIND_ROLE = Qt.ItemDataRole.UserRole


class RepresentativeCoverSettingsGroup:
    """Settings > Artwork: the representative cover rows."""

    def __init__(self, settings: UserSettings) -> None:
        self.kinds = QListWidget()
        self.kinds.setObjectName("representativeCoverKindsList")
        self.kinds.setAccessibleName(
            "Representative cover kinds to search, in order; checked kinds are searched"
        )
        self.kinds.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.kinds.setMaximumHeight(96)
        set_search_terms(
            self.kinds, "representative cover", "no cover", "artist photo", "wikimedia", "keyword"
        )
        self.move_up = QPushButton("Move Up")
        self.move_up.setObjectName("representativeCoverKindUpButton")
        self.move_up.setAccessibleName("Search the selected representative cover kind earlier")
        self.move_up.setMinimumSize(24, 28)
        self.move_up.clicked.connect(lambda: self._move(-1))
        self.move_down = QPushButton("Move Down")
        self.move_down.setObjectName("representativeCoverKindDownButton")
        self.move_down.setAccessibleName("Search the selected representative cover kind later")
        self.move_down.setMinimumSize(24, 28)
        self.move_down.clicked.connect(lambda: self._move(1))
        self.kinds_panel = QWidget()
        panel = QHBoxLayout(self.kinds_panel)
        panel.setContentsMargins(0, 0, 0, 0)
        panel.addWidget(self.kinds, 1)
        buttons = QVBoxLayout()
        buttons.addWidget(self.move_up)
        buttons.addWidget(self.move_down)
        buttons.addStretch(1)
        panel.addLayout(buttons)
        self.generated = WrappingCheckBox("Offer a generated text cover last")
        self.generated.setObjectName("representativeCoverGeneratedCheckBox")
        self.generated.setAccessibleName(
            "Offer a locally drawn text cover of the album and artist as the last representative "
            "cover"
        )
        set_search_terms(self.generated, "representative cover", "generated", "text cover")
        self.show_posters = WrappingCheckBox("Include Wikimedia Commons show posters")
        self.show_posters.setObjectName("artworkShowPostersCheckBox")
        self.show_posters.setAccessibleName("Look for show posters")
        set_search_terms(self.show_posters, "live", "bootleg", "concert", "poster", "Wikimedia")
        self.choices: dict[str, QComboBox] = {}
        names = {
            "representative_generated_cover_text": (
                "representativeGeneratedCoverTextComboBox",
                "What a generated text cover shows: the album and artist, the artist alone or "
                "the album alone",
                ("representative cover", "generated", "text cover", "artist only"),
            ),
            "representative_cover_license": (
                "representativeCoverLicenseComboBox",
                "The Wikimedia Commons licences a representative cover may have",
                ("representative cover", "licence", "license", "wikimedia", "creative commons"),
            ),
            "full_auto_representative_covers": (
                "fullAutoRepresentativeCoversComboBox",
                "Whether Full Auto may embed a representative cover",
                ("representative cover", "Full Auto", "automatic cover"),
            ),
            # 0.7.95: film or TV tie-ins.
            "representative_cover_tie_in": (
                "representativeCoverTieInComboBox",
                "Whether a film or TV tie-in cover of the act ranks after the act's other images",
                ("representative cover", "tie-in", "soundtrack cover", "TV", "film"),
            ),
        }
        for field, (object_name, accessible, terms) in names.items():
            combo = QComboBox()
            for label, value in _CHOICES[field]:
                combo.addItem(label, value)
            combo.setObjectName(object_name)
            combo.setAccessibleName(accessible)
            set_search_terms(combo, *terms)
            self.choices[field] = combo
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(ROW_LABELS["representative_cover_kinds"], self.kinds_panel)
        form.addRow(ROW_LABELS["representative_cover_generated"], self.generated)
        form.addRow(ROW_LABELS["artwork_show_posters_enabled"], self.show_posters)
        for field, combo in self.choices.items():
            form.addRow(ROW_LABELS[field], combo)

    def set_values(self, settings: UserSettings) -> None:
        self.kinds.clear()
        chosen = list(settings.representative_cover_kinds)
        for kind in [*chosen, *(kind for kind in SEARCHED_KINDS if kind not in chosen)]:
            item = QListWidgetItem(KIND_NAMES[kind])
            item.setData(_KIND_ROLE, kind)
            item.setFlags(
                Qt.ItemFlag.ItemIsEnabled
                | Qt.ItemFlag.ItemIsSelectable
                | Qt.ItemFlag.ItemIsUserCheckable
            )
            item.setCheckState(Qt.CheckState.Checked if kind in chosen else Qt.CheckState.Unchecked)
            self.kinds.addItem(item)
        self.generated.setChecked(settings.representative_cover_generated)
        self.show_posters.setChecked(settings.artwork_show_posters_enabled)
        for field, combo in self.choices.items():
            combo.setCurrentIndex(max(combo.findData(getattr(settings, field)), 0))

    def kind_order(self) -> list[str]:
        """The checked kinds, in the list's order."""

        result: list[str] = []
        for row in range(self.kinds.count()):
            item = self.kinds.item(row)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                result.append(str(item.data(_KIND_ROLE)))
        return result

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {
            "representative_cover_kinds": self.kind_order(),
            "representative_cover_generated": self.generated.isChecked(),
            "artwork_show_posters_enabled": self.show_posters.isChecked(),
            **{field: str(combo.currentData()) for field, combo in self.choices.items()},
        }

    def _move(self, offset: int) -> None:
        row = self.kinds.currentRow()
        target = row + offset
        if row < 0 or not 0 <= target < self.kinds.count():
            return
        item = self.kinds.takeItem(row)
        self.kinds.insertItem(target, item)
        self.kinds.setCurrentRow(target)


__all__ = ["KIND_NAMES", "ROW_LABELS", "RepresentativeCoverSettingsGroup"]
