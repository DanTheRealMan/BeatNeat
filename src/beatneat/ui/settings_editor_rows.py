"""Form rows for scalar Settings values, optionally limited to one category."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, ClassVar, Literal

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QLineEdit,
    QPlainTextEdit,
    QSpinBox,
    QWidget,
)

from beatneat.config import UserSettings
from beatneat.ui.exact_values import entered_names, show_names
from beatneat.ui.settings_captions import choice_caption, field_caption
from beatneat.ui.settings_workspace import set_search_terms
from beatneat.ui.wrapping_check_box import WrappingCheckBox

if TYPE_CHECKING:
    from beatneat.ui.album_choice_settings import _Row


@dataclass(frozen=True, slots=True)
class ScalarSettingRow:
    field: str
    label: str
    object_name: str
    accessible: str
    # "names": one name per line (``domain/name_lists``).
    kind: Literal["choice", "number", "switch", "checkbox", "text", "names"]
    choices: tuple[tuple[str, str], ...] = ()
    minimum: int = 0
    maximum: int = 0
    step: int = 1
    suffix: str = ""
    special_value_text: str = ""
    # The switch's own text, or the text box's placeholder.
    text: str = ""
    text_limit: int | None = None
    terms: tuple[str, ...] = ()
    tooltip: str = ""

    @classmethod
    def from_choice_or_number(cls, row: _Row) -> ScalarSettingRow:
        return cls(
            row.field,
            row.label,
            row.object_name,
            row.accessible,
            "choice" if row.choices else "number",
            row.choices,
            minimum=row.minimum,
            maximum=row.maximum,
            suffix=row.suffix,
            terms=row.terms,
        )


class ScalarSettingsEditors:
    rows: ClassVar[tuple[ScalarSettingRow, ...]]
    search_prefix: ClassVar[tuple[str, ...]] = ()

    def __init__(self, settings: UserSettings, fields: tuple[str, ...] | None = None) -> None:
        self._rows = tuple(row for row in self.rows if fields is None or row.field in fields)
        self.controls: dict[str, QWidget] = {}
        for row in self._rows:
            control: QWidget
            if row.kind == "choice":
                combo = QComboBox()
                for label, value in row.choices:
                    combo.addItem(choice_caption(row.field, value, label), value)
                control = combo
            elif row.kind == "number":
                spin = QSpinBox()
                spin.setRange(row.minimum, row.maximum)
                spin.setSingleStep(row.step)
                spin.setSuffix(row.suffix)
                spin.setSpecialValueText(row.special_value_text)
                control = spin
            elif row.kind == "switch":
                control = WrappingCheckBox(choice_caption(row.field, "switch", row.text))
            elif row.kind == "checkbox":
                control = QCheckBox(row.text)
            elif row.kind == "names":
                names = QPlainTextEdit()
                names.setPlaceholderText(row.text)
                names.setMaximumHeight(96)
                control = names
            else:
                edit = QLineEdit()
                edit.setPlaceholderText(row.text)
                if row.text_limit is not None:
                    edit.setMaxLength(row.text_limit)
                control = edit
            control.setObjectName(row.object_name)
            control.setAccessibleName(choice_caption(row.field, "accessible", row.accessible))
            if row.terms:
                set_search_terms(control, *self.search_prefix, *row.terms)
            if row.tooltip:
                control.setToolTip(choice_caption(row.field, "tooltip", row.tooltip))
            self.controls[row.field] = control
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        self._add_ordered_rows(form, self._rows)

    def _add_ordered_rows(
        self, form: QFormLayout, rows: tuple[ScalarSettingRow | _Row, ...]
    ) -> None:
        for row in rows:
            form.addRow(field_caption(row.field, row.label), self.controls[row.field])

    def set_values(self, settings: UserSettings) -> None:
        for field, control in self.controls.items():
            value = getattr(settings, field)
            if isinstance(control, QComboBox):
                control.setCurrentIndex(max(control.findData(value), 0))
            elif isinstance(control, QSpinBox):
                control.setValue(int(value))
            elif isinstance(control, QCheckBox):
                control.setChecked(bool(value))
            elif isinstance(control, QLineEdit):
                control.setText(str(value or ""))
            elif isinstance(control, QPlainTextEdit):
                show_names(control, value)

    def values(self) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for field, control in self.controls.items():
            if isinstance(control, QComboBox):
                result[field] = str(control.currentData())
            elif isinstance(control, QSpinBox):
                result[field] = control.value()
            elif isinstance(control, QCheckBox):
                result[field] = control.isChecked()
            elif isinstance(control, QLineEdit):
                result[field] = control.text().strip()
            elif isinstance(control, QPlainTextEdit):
                result[field] = entered_names(control)
        return result

    def field_widgets(self) -> dict[str, QWidget]:
        return self.controls.copy()
