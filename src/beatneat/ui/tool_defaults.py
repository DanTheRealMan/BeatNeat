"""Single profile-backed starting choices. No execution authority."""

from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QWidget

from beatneat.config import UserSettings
from beatneat.ui.setting_details.tool_defaults import ROWS


def folder_recursive(settings: UserSettings) -> bool:
    return (
        settings.default_recursive
        if settings.tool_folder_depth == "library"
        else settings.tool_folder_depth == "below"
    )


def repair_checks(settings: UserSettings) -> tuple[str, ...]:
    from beatneat.ui.repair_files_tool import KINDS

    return tuple(
        kind for kind in (*KINDS, "hidden_songs") if getattr(settings, "tool_check_" + kind, False)
    )


class ToolDefaults:
    rows = ROWS

    def __init__(self, settings: UserSettings, fields: tuple[str, ...] | None = None) -> None:
        self.controls: dict[str, QCheckBox | QComboBox] = {}
        for row in ROWS:
            if fields is not None and row.field not in fields:
                continue
            control: QCheckBox | QComboBox
            if row.choices:
                control = QComboBox()
                for value, label in row.choices:
                    control.addItem(label if isinstance(label, str) else label(), value)
            else:
                control = QCheckBox()
            control.setObjectName(row.control)
            control.setAccessibleName(row.label())
            control.setToolTip(row.note())
            self.controls[row.field] = control
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        for row in ROWS:
            if row.field in self.controls:
                form.addRow(row.label(), self.controls[row.field])

    def set_values(self, settings: UserSettings) -> None:
        for key, control in self.controls.items():
            value = getattr(settings, key)
            if isinstance(control, QCheckBox):
                control.setChecked(value)
            else:
                control.setCurrentIndex(control.findData(value))

    def values(self) -> dict[str, object]:
        return {
            k: c.isChecked() if isinstance(c, QCheckBox) else c.currentData()
            for k, c in self.controls.items()
        }

    def field_widgets(self) -> dict[str, QWidget]:
        return dict(self.controls)
