"""Read-only shortcuts beside the write protections. Editors can stay deferred."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import QFormLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from beatneat.config import UserSettings
from beatneat.ui import messages_full_auto as auto
from beatneat.ui import review_messages as words
from beatneat.ui.settings_captions import choice_caption

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow

_MAIN = {
    "field_policy_cover": words.SETTINGS_FIELD_FIELD_POLICY_COVER,
    "artwork_scope": words.COVER_SCOPE,
    "artwork_selection": words.COVER_SELECTION,
    "full_auto_reviewed_metadata": auto.REVIEWED_METADATA,
    "full_auto_moderate_evidence": words.CONTENT_MODERATE,
    "plex_sync_mode": words.CONTENT_PLEX,
}
_MORE = {
    "artwork_replacement": words.COVER_REPLACEMENT,
    "reviewer_decisions_in_full_auto": words.CONTENT_REVIEW,
    "reviewed_cover_replace_on": words.CONTENT_REPLACE,
    "cover_write_skip_identical": words.CONTENT_IDENTICAL,
    "cover_write_keep_larger_existing": words.CONTENT_LARGER,
    "reviewer_decision_covers_in_full_auto": words.CONTENT_PIN,
    "reviewer_decision_stale_route": words.SETTINGS_FIELD_STALE_DECISIONS,
    "research_confidence_threshold_percent": words.CONTENT_THRESHOLD,
}

_LABELS = _MAIN | _MORE

# Short labels for choices whose editors also show a recommendation or longer explanation.
_VALUES = {
    "apply_confident_fields": words.CONTENT_FIELDS,
    "hold_track": words.CONTENT_HOLD,
    "skip": auto.SKIP_SONG,
    "manual": words.CONTENT_MANUAL,
    "automatic": words.CONTENT_AUTO,
    "prepare": words.CONTENT_PREPARE,
    "wrong_or_missing": words.CONTENT_WRONG,
    "also_small_or_foreign": words.CONTENT_SMALL,
    "ordinary": words.CONTENT_USUAL,
    "ordinary_attention": words.CONTENT_FLAG,
    "hold": words.CONTENT_HOLD,
}


def _saved_value(settings: UserSettings, field: str) -> str:
    value = getattr(settings, field)
    if isinstance(value, bool):
        text = words.SETTINGS_CHOICE_REVIEW_ALBUM_MODE_ON() if value else words.HOME_OFF()
    elif field == "research_confidence_threshold_percent":
        text = f"{value} %"
    elif field in {
        "artwork_selection",
        "artwork_replacement",
        "artwork_scope",
        "field_policy_cover",
        "full_auto_reviewed_metadata",
    }:
        key = "policy" if field == "field_policy_cover" else field
        text = choice_caption(key, value, "")
    else:
        text = _VALUES[value]()
    active = True
    if field == "artwork_replacement":
        active = settings.artwork_selection == "high_confidence"
    elif field == "plex_sync_mode":
        active = settings.plex_enabled
    elif field == "research_confidence_threshold_percent":
        active = settings.research_confidence_routing == "calibrated"
    elif field in {"reviewer_decision_covers_in_full_auto", "reviewer_decision_stale_route"}:
        active = settings.full_auto_processing_enabled and settings.reviewer_decisions_in_full_auto
    elif field in {
        "reviewer_decisions_in_full_auto",
        "full_auto_moderate_evidence",
        "full_auto_reviewed_metadata",
        "reviewed_cover_replace_on",
    }:
        active = settings.full_auto_processing_enabled
    return text if active else words.CONTENT_INACTIVE(value=text)


class ContentPreferences(QWidget):
    """Open the original field by key. Never construct another editor or read a database."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__()
        self._window = window
        self._values: dict[str, QLabel] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 12, 0, 0)
        title = QLabel(words.CONTENT_LINKS())
        title.setProperty("typeStyle", "bodyStrong")
        layout.addWidget(title)
        tip = QLabel(words.CONTENT_TIP())
        tip.setWordWrap(True)
        layout.addWidget(tip)
        layout.addWidget(self._links(tuple(_MAIN)))
        more = QPushButton(words.SETTINGS_ADVANCED())
        more.setObjectName("safetyContentAdvanced")
        more.setAccessibleName(f"{title.text()} · {more.text()}")
        more.setMinimumHeight(28)
        more.setCheckable(True)
        layout.addWidget(more)
        extra = self._links(tuple(_MORE))
        layout.addWidget(extra)
        extra.hide()
        more.toggled.connect(extra.setVisible)
        self.refresh(window._user_settings)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        # A tool can save a choice while Settings is closed.
        self.refresh(self._window._user_settings)

    def _links(self, fields: tuple[str, ...]) -> QWidget:
        block = QWidget()
        layout = QFormLayout(block)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        for field in fields:
            caption = _LABELS[field]()
            link = QPushButton(caption)
            link.setMinimumHeight(28)
            link.setAccessibleName(caption)
            link.setObjectName(f"safetyOpen_{field}")
            link.clicked.connect(partial(self._open, field))
            value = self._values[field] = QLabel()
            value.setWordWrap(True)
            value.setObjectName(f"safetyValue_{field}")
            layout.addRow(link, value)
        return block

    def _open(self, field: str) -> None:
        self._window.settings_workspace.open_field(field)

    def refresh(self, settings: UserSettings) -> None:
        for field, label in self._values.items():
            label.setText(_saved_value(settings, field))
            label.setAccessibleName(f"{_LABELS[field]()} · {label.text()}")
