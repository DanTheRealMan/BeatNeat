"""Settings > Safety: how each write's recovery capacity check measures the recovery folder.

Full Auto checks the recovery capacity two to four times per written file. A check that walks the
whole recovery folder whenever its 120 s figures run out can take longer than the figures last on
a large network folder (tens of thousands of files and folders on a NAS), so concurrent tranche
jobs sit idle most of the time. These rows (below the recovery limits) choose how the checks
measure:

* Recovery usage check (``recovery_usage_check``): background refresh (the figures answer while
  a background walk refreshes them), walk when stale (whenever the figures are older than 120 s),
  walk every check;
* Recovery usage refresh (``recovery_usage_refresh_minutes``, 1-120 min);
* Recovery usage headroom (``recovery_usage_headroom_percent``, 1-50 %).

The three are machine-local (they time this computer's recovery volume) and never exported in a
settings profile. Each row's info button and search text come from its settings-reference row and
its informational (``ui/setting_details/production_fixes_0793.py``).
"""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtWidgets import QComboBox, QFormLayout, QSpinBox

from beatneat.config import UserSettings
from beatneat.ui.settings_captions import choice_caption, field_caption

CHECK_CHOICES: Final[tuple[tuple[str, str], ...]] = (
    ("Refresh in the background · Recommended", "background_refresh"),
    ("Walk the folder when the figures are stale", "walk_when_stale"),
    ("Walk the folder for every check", "walk_every_check"),
)
CHECK_LABEL: Final = "Recovery usage check"
REFRESH_LABEL: Final = "Recovery usage refresh"
HEADROOM_LABEL: Final = "Recovery usage headroom"


class RecoveryUsageSettingsGroup:
    """Build, load and read the recovery usage rows of a Settings form."""

    def __init__(self, settings: UserSettings) -> None:
        self.check = QComboBox()
        self.check.setObjectName("recoveryUsageCheckComboBox")
        self.check.setAccessibleName("How a write's recovery capacity check measures the folder")
        for label, value in CHECK_CHOICES:
            self.check.addItem(choice_caption("recovery_usage_check", value, label), value)
        self.check.setToolTip(
            "Refresh in the background: a check answers from the last walk of the recovery "
            "folder plus the writes allowed since, while a background walk refreshes the "
            "figures; a check near a limit and every refusal still walk the folder first. Walk "
            "when stale: walk whenever the figures are older than 120 s. Walk every check: walk "
            "each time (slow on a large network folder)."
        )
        self.refresh_minutes = QSpinBox()
        self.refresh_minutes.setObjectName("recoveryUsageRefreshMinutesSpinBox")
        self.refresh_minutes.setAccessibleName("Minutes between background walks")
        self.refresh_minutes.setRange(1, 120)
        self.refresh_minutes.setSuffix(" min")
        self.refresh_minutes.setToolTip(
            "How old the figures may be before a background walk refreshes them (background "
            "refresh). Default 15 minutes."
        )
        self.headroom_percent = QSpinBox()
        self.headroom_percent.setObjectName("recoveryUsageHeadroomPercentSpinBox")
        self.headroom_percent.setAccessibleName(
            "Percent below each recovery limit stale figures must stay"
        )
        self.headroom_percent.setRange(1, 50)
        self.headroom_percent.setSuffix(" %")
        self.headroom_percent.setToolTip(
            "Stale figures answer a check only while the write, plus everything allowed since "
            "the walk, stays this far below each recovery limit; closer to a limit the folder is "
            "walked first. Default 10%."
        )
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(field_caption("recovery_usage_check", CHECK_LABEL), self.check)
        form.addRow(
            field_caption("recovery_usage_refresh_minutes", REFRESH_LABEL), self.refresh_minutes
        )
        form.addRow(
            field_caption("recovery_usage_headroom_percent", HEADROOM_LABEL), self.headroom_percent
        )

    def set_values(self, settings: UserSettings) -> None:
        index = self.check.findData(settings.recovery_usage_check)
        self.check.setCurrentIndex(max(0, index))
        self.refresh_minutes.setValue(settings.recovery_usage_refresh_minutes)
        self.headroom_percent.setValue(settings.recovery_usage_headroom_percent)

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {
            "recovery_usage_check": str(self.check.currentData()),
            "recovery_usage_refresh_minutes": self.refresh_minutes.value(),
            "recovery_usage_headroom_percent": self.headroom_percent.value(),
        }
