"""The additional indexed fields in a playlist's Rules editor."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, cast

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QPushButton, QVBoxLayout, QWidget

from beatneat.domain.playlist_recipe_fields import (
    ADDITIONAL_PLAYLIST_FIELDS,
    PlaylistField,
    PlaylistMetadataRule,
    PlaylistRuleOperator,
    playlist_field_operators,
    playlist_numeric_rule_field,
)
from beatneat.messages import Message
from beatneat.ui import review_messages as words

_FIELDS = {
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


def field_label(key: PlaylistField) -> str:
    return _FIELDS[key]()


_OPERATOR_LABELS: dict[PlaylistRuleOperator, Message] = {
    "is": words.RECIPE_METADATA_IS,
    "contains": words.RECIPE_METADATA_CONTAINS,
    "at_least": words.RECIPE_METADATA_LOWER,
    "at_most": words.RECIPE_METADATA_UPPER,
}


@dataclass(slots=True)
class _FieldRow:
    container: QWidget
    field: QComboBox
    comparison: QComboBox
    value: QLineEdit


class PlaylistMetadataEditor(QWidget):
    changed = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAccessibleName(words.RECIPE_METADATA_RULES())
        self._rows: list[_FieldRow] = []
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self.add_button = QPushButton(words.RECIPE_METADATA_ADD(), self, autoDefault=False)
        self.add_button.setMinimumHeight(24)
        self.add_button.clicked.connect(lambda: self._add_row())
        self._layout.addWidget(self.add_button)

    def _operators(self, row: _FieldRow) -> None:
        key = cast("PlaylistField", row.field.currentData())
        with_signals = row.comparison.blockSignals(True)
        try:
            row.comparison.clear()
            for operator in playlist_field_operators(key):
                row.comparison.addItem(_OPERATOR_LABELS[operator](), operator)
        finally:
            row.comparison.blockSignals(with_signals)
        row.value.setPlaceholderText(
            words.RECIPE_METADATA_NUMBER()
            if playlist_numeric_rule_field(key)
            else words.RECIPE_METADATA_VALUE()
        )
        self.changed.emit()

    def _add_row(self, rule: PlaylistMetadataRule | None = None) -> None:
        if len(self._rows) >= 25:
            return
        container = QWidget(self)
        form = QVBoxLayout(container)
        form.setContentsMargins(0, 0, 0, 0)
        line = QHBoxLayout()
        field = QComboBox(container)
        field.setAccessibleName(words.RECIPE_METADATA_FIELD())
        for key in ADDITIONAL_PLAYLIST_FIELDS:
            field.addItem(field_label(key), key)
        comparison = QComboBox(container)
        comparison.setAccessibleName(words.RECIPE_METADATA_COMPARISON())
        remove = QPushButton(words.RECIPE_METADATA_REMOVE(), container, autoDefault=False)
        remove.setAccessibleName(words.RECIPE_METADATA_REMOVE_RULE())
        value = QLineEdit(container)
        value.setAccessibleName(words.RECIPE_METADATA_RULE_VALUE())
        row = _FieldRow(container, field, comparison, value)
        if rule is not None:
            field.setCurrentIndex(field.findData(rule.field))
        self._operators(row)
        if rule is not None:
            comparison.setCurrentIndex(comparison.findData(rule.operator))
            value.setText(str(rule.value))
        line.addWidget(field, 1)
        line.addWidget(comparison)
        form.addLayout(line)
        detail = QHBoxLayout()
        detail.addWidget(value, 1)
        detail.addWidget(remove)
        form.addLayout(detail)
        field.currentIndexChanged.connect(lambda: self._operators(row))
        comparison.currentIndexChanged.connect(self.changed)
        value.textChanged.connect(self.changed)
        remove.clicked.connect(lambda: self._remove_row(row))
        self._rows.append(row)
        self._layout.insertWidget(self._layout.count() - 1, container)
        self.add_button.setEnabled(len(self._rows) < 25)
        self.changed.emit()

    def _remove_row(self, row: _FieldRow) -> None:
        self._rows.remove(row)
        self._layout.removeWidget(row.container)
        row.container.hide()
        row.container.deleteLater()
        self.add_button.setEnabled(True)
        self.changed.emit()

    def set_rules(self, values: list[dict[str, Any]]) -> None:
        for row in tuple(self._rows):
            self._remove_row(row)
        for value in values:
            self._add_row(PlaylistMetadataRule.model_validate(value))

    def rules(self) -> list[dict[str, Any]]:
        results = []
        for row in self._rows:
            field = cast("PlaylistField", row.field.currentData())
            operator = cast("PlaylistRuleOperator", row.comparison.currentData())
            text = row.value.text().strip()
            try:
                value = float(text) if playlist_numeric_rule_field(field) else text
                rule = PlaylistMetadataRule(field=field, operator=operator, value=value)
            except (ValueError, OverflowError) as error:
                raise ValueError(words.RECIPE_METADATA_INVALID(field=field_label(field))) from error
            results.append(rule.model_dump(mode="json"))
        return results
