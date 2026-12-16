"""The additional indexed fields in a playlist's Rules editor."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, cast

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QPushButton, QVBoxLayout, QWidget

from beatneat.domain.playlist_recipe_fields import (
    ADDITIONAL_PLAYLIST_FIELDS,
    PLAYLIST_FIELD_LABELS,
    PlaylistField,
    PlaylistMetadataRule,
    PlaylistRuleOperator,
    playlist_field_operators,
    playlist_numeric_rule_field,
)

_OPERATOR_LABELS: dict[PlaylistRuleOperator, str] = {
    "is": "Is",
    "contains": "Contains",
    "at_least": "At least",
    "at_most": "At most",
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
        self.setAccessibleName("Playlist metadata rules")
        self._rows: list[_FieldRow] = []
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self.add_button = QPushButton("Add field rule", self, autoDefault=False)
        self.add_button.setMinimumHeight(24)
        self.add_button.clicked.connect(lambda: self._add_row())
        self._layout.addWidget(self.add_button)

    def _operators(self, row: _FieldRow) -> None:
        key = cast("PlaylistField", row.field.currentData())
        with_signals = row.comparison.blockSignals(True)
        try:
            row.comparison.clear()
            for operator in playlist_field_operators(key):
                row.comparison.addItem(_OPERATOR_LABELS[operator], operator)
        finally:
            row.comparison.blockSignals(with_signals)
        row.value.setPlaceholderText("Number" if playlist_numeric_rule_field(key) else "Value")
        self.changed.emit()

    def _add_row(self, rule: PlaylistMetadataRule | None = None) -> None:
        if len(self._rows) >= 25:
            return
        container = QWidget(self)
        form = QVBoxLayout(container)
        form.setContentsMargins(0, 0, 0, 0)
        line = QHBoxLayout()
        field = QComboBox(container)
        field.setAccessibleName("Playlist rule field")
        for key in ADDITIONAL_PLAYLIST_FIELDS:
            field.addItem(PLAYLIST_FIELD_LABELS[key], key)
        comparison = QComboBox(container)
        comparison.setAccessibleName("Playlist rule comparison")
        remove = QPushButton("Remove", container, autoDefault=False)
        remove.setAccessibleName("Remove this playlist rule")
        value = QLineEdit(container)
        value.setAccessibleName("Playlist rule value")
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
                raise ValueError(
                    f"Enter a valid value for {PLAYLIST_FIELD_LABELS[field]}."
                ) from error
            results.append(rule.model_dump(mode="json"))
        return results
