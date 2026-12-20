"""Settings > Identification and research > Review view preferences.

The rows control whether the evidence drawer opens by itself, how Why this proposal starts,
what hovering a queue row shows and (0.8.58) what the K key does and the state Review opens
on. Their tooltips, info buttons
and search text come from their settings-reference summaries and informationals
(``ui/setting_details/review_evidence.py``).
"""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtWidgets import QComboBox, QFormLayout, QWidget

from beatneat.config import UserSettings
from beatneat.domain.review_album_agreement import ALBUM_AGREEMENT_CHOICES
from beatneat.ui.album_choice_settings import _Row
from beatneat.ui.settings_captions import choice_caption, field_caption
from beatneat.ui.settings_workspace import set_search_terms

ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "review_album_mode",
        "Album mode in Review",
        "reviewAlbumModeComboBox",
        "Whether Album mode is available in Review",
        (("Off", "off"), ("On", "on")),
        terms=("album", "review", "batch", "approve", "disc", "folder", "undo"),
    ),
    _Row(
        "review_album_agreement",
        "Album agreement in Review",
        "reviewAlbumAgreementComboBox",
        "How many selected proposals must name an album before some can agree",
        ALBUM_AGREEMENT_CHOICES,
        terms=("album", "review", "agree", "approve", "tie", "majority"),
    ),
    _Row(
        "review_evidence_drawer",
        "Review evidence",
        "reviewEvidenceDrawerComboBox",
        "Whether Review's evidence drawer opens by itself",
        (
            ("When I open it · Recommended", "on_demand"),
            ("Always show evidence", "always"),
        ),
        terms=("evidence", "drawer", "review", "candidates", "releases", "always show"),
    ),
    _Row(
        "review_why_pane_start",
        "Why this proposal at start",
        "reviewWhyPaneStartComboBox",
        "How the Why this proposal pane starts",
        (
            ("Collapsed · Recommended", "collapsed"),
            ("Expanded", "expanded"),
            ("As last left", "last"),
        ),
        terms=("why", "review", "proposal", "collapsed", "expanded", "confidence"),
    ),
    _Row(
        "review_row_hover",
        "Hovering a Review row",
        "reviewRowHoverComboBox",
        "What hovering a row of Review's queue shows",
        (
            ("Show a card · Recommended", "card"),
            ("Show the path and verdict", "short_text"),
            ("Show nothing", "off"),
        ),
        terms=("hover", "card", "tooltip", "review", "row", "pointer", "summary"),
    ),
    _Row(
        "review_k_key",
        "The K key in Review",
        "reviewKKeyComboBox",
        "What the K key does in Review",
        (
            ("Keep as is · Recommended", "keep"),
            ("Previous proposal", "previous"),
        ),
        terms=("key", "keyboard", "shortcut", "keep as is", "previous", "review", "k"),
    ),
    _Row(
        "review_start_state",
        "Review opens on",
        "reviewStartStateComboBox",
        "The state Review opens on",
        (
            ("To decide · Recommended", "decide"),
            ("Every state", "all"),
        ),
        terms=("review", "opens", "start", "state", "to decide", "every state", "segment"),
    ),
)
ROW_LABELS: Final[dict[str, str]] = {row.field: row.label for row in ROWS}


class ReviewEvidenceSettingsGroup:
    """Build, load and read Review's view-preference rows."""

    def __init__(self, settings: UserSettings) -> None:
        self.controls: dict[str, QComboBox] = {}
        for row in ROWS:
            combo = QComboBox()
            for label, value in row.choices:
                combo.addItem(choice_caption(row.field, value, label), value)
            combo.setObjectName(row.object_name)
            combo.setAccessibleName(row.accessible)
            set_search_terms(combo, *row.terms)
            self.controls[row.field] = combo
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        for row in ROWS:
            form.addRow(field_caption(row.field, row.label), self.controls[row.field])

    def set_values(self, settings: UserSettings) -> None:
        for field, control in self.controls.items():
            control.setCurrentIndex(max(control.findData(getattr(settings, field)), 0))

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {field: str(control.currentData()) for field, control in self.controls.items()}

    def field_widgets(self) -> dict[str, QWidget]:
        return dict(self.controls)


__all__ = ["ROWS", "ROW_LABELS", "ReviewEvidenceSettingsGroup"]
