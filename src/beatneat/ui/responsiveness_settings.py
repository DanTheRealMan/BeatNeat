"""Settings > Appearance & diagnostics: the responsiveness monitor (0.8.33).

Two rows below Diagnostics:

* Responsiveness monitor (``responsiveness_monitor_enabled``, off): log each time the window does
  not answer for longer than the threshold, with where the program was, to
  ``responsiveness.jsonl`` in the Logs folder (``ui/responsiveness_monitor.py``);
* Responsiveness monitor: log stalls over (``responsiveness_monitor_threshold_ms``, 200 ms).

Both are machine-local (a diagnostic of this computer): settings profiles never carry them. The
rows' info buttons and search text come from their settings-reference rows and their
informationals (``ui/setting_details/appearance.py``).
"""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtWidgets import QCheckBox, QFormLayout, QSpinBox, QWidget

from beatneat.config import UserSettings
from beatneat.ui.settings_workspace import set_search_terms
from beatneat.ui.wrapping_check_box import WrappingCheckBox

ENABLED_ROW: Final = "Responsiveness monitor"
THRESHOLD_ROW: Final = "Responsiveness monitor: log stalls over"
ROW_LABELS: Final[dict[str, str]] = {
    "responsiveness_monitor_enabled": ENABLED_ROW,
    "responsiveness_monitor_threshold_ms": THRESHOLD_ROW,
}
_TERMS: Final = ("responsive", "slow", "freeze", "stall", "hang", "lag", "diagnostic", "log")


class ResponsivenessSettingsGroup:
    """Build, load and read the responsiveness monitor's two rows."""

    def __init__(self, settings: UserSettings) -> None:
        self.enabled: QCheckBox = WrappingCheckBox(
            "Log each time the window does not answer, with where the program was"
        )
        self.enabled.setObjectName("responsivenessMonitorCheckBox")
        self.enabled.setAccessibleName("Responsiveness monitor")
        set_search_terms(self.enabled, *_TERMS)
        self.threshold = QSpinBox()
        self.threshold.setObjectName("responsivenessMonitorThresholdSpinBox")
        self.threshold.setAccessibleName(
            "How long the window must not answer before the responsiveness monitor logs it"
        )
        self.threshold.setRange(100, 5000)
        self.threshold.setSingleStep(50)
        self.threshold.setSuffix(" ms")
        set_search_terms(self.threshold, *_TERMS)
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(ENABLED_ROW, self.enabled)
        form.addRow(THRESHOLD_ROW, self.threshold)

    def set_values(self, settings: UserSettings) -> None:
        self.enabled.setChecked(bool(settings.responsiveness_monitor_enabled))
        self.threshold.setValue(int(settings.responsiveness_monitor_threshold_ms))

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {
            "responsiveness_monitor_enabled": self.enabled.isChecked(),
            "responsiveness_monitor_threshold_ms": self.threshold.value(),
        }

    def field_widgets(self) -> dict[str, QWidget]:
        return {
            "responsiveness_monitor_enabled": self.enabled,
            "responsiveness_monitor_threshold_ms": self.threshold,
        }


__all__ = ["ENABLED_ROW", "ROW_LABELS", "THRESHOLD_ROW", "ResponsivenessSettingsGroup"]
