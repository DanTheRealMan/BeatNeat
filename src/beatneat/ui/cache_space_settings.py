"""Settings > Library and scanning > Disk space and cache: when the cache-space banner shows.

The shell's cache-space banner (``ui/window_banners.py``) watches the free share of the volume
that holds the application cache. These two rows (0.8.17) set its thresholds:

* Cache volume: warn below (``cache_space_warning_percent``, 15 %): the warning banner;
* Cache volume: danger below (``cache_space_danger_percent``, 5 %): the danger banner (never above
  the warning share).

Both are machine-local (the cache volume is this computer's): settings profiles never carry them.
The rows' info buttons and search text come from their settings-reference rows and their
informationals (``ui/setting_details/providers.py``).
"""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtWidgets import QComboBox, QFormLayout, QSpinBox, QWidget

from beatneat.config import UserSettings
from beatneat.ui.settings_workspace import set_search_terms

WARNING_ROW: Final = "Cache volume: warn below"
DANGER_ROW: Final = "Cache volume: danger below"
ROW_LABELS: Final[dict[str, str]] = {
    "cache_space_warning_percent": WARNING_ROW,
    "cache_space_danger_percent": DANGER_ROW,
}
_RETENTION_CHOICES: Final[tuple[tuple[str, int | None], ...]] = (
    ("1 day", 1),
    ("7 days", 7),
    ("14 days", 14),
    ("30 days · Recommended", 30),
    ("60 days", 60),
    ("90 days", 90),
    ("180 days", 180),
    ("1 year", 365),
    ("Unlimited · no automatic expiry", None),
)


class CacheRetentionSettingsGroup:
    """Keep custom retention values supplied by saved settings and imports."""

    def __init__(self, settings: UserSettings) -> None:
        self.retention = QComboBox()
        self.retention.setObjectName("cacheTtlDaysComboBox")
        self.retention.setToolTip(
            "Choose how long normalized non-secret provider results remain reusable. "
            "Shortening this policy prunes older cache data after Save settings."
        )
        for label, days in _RETENTION_CHOICES:
            self.retention.addItem(label, days)
        self._select_retention(settings.cache_ttl_days, "current")

    def _select_retention(self, days: int | None, origin: str) -> None:
        index = self.retention.findData(days)
        if index < 0:
            self.retention.addItem(f"{days} days · {origin}", days)
            index = self.retention.count() - 1
        self.retention.setCurrentIndex(index)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow("Cache retention", self.retention)

    def set_values(self, settings: UserSettings) -> None:
        self._select_retention(settings.cache_ttl_days, "imported")

    def values(self) -> dict[str, Any]:
        return {"cache_ttl_days": self.retention.currentData()}

    def field_widgets(self) -> dict[str, QWidget]:
        return {"cache_ttl_days": self.retention}


class CacheSpaceSettingsGroup:
    """Build, load and read the cache-space banner's two thresholds."""

    def __init__(self, settings: UserSettings) -> None:
        self.warning = self._spin(
            "cacheSpaceWarningPercentSpinBox",
            "Free space on the cache volume under which the cache-space banner warns",
        )
        self.danger = self._spin(
            "cacheSpaceDangerPercentSpinBox",
            "Free space on the cache volume under which the cache-space banner is a danger banner",
        )
        self.set_values(settings)

    @staticmethod
    def _spin(name: str, accessible: str) -> QSpinBox:
        spin = QSpinBox()
        spin.setObjectName(name)
        spin.setAccessibleName(accessible)
        spin.setRange(1, 50)
        spin.setSuffix(" % free")
        set_search_terms(spin, "cache", "disk space", "free space", "banner", "nearly full")
        return spin

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(WARNING_ROW, self.warning)
        form.addRow(DANGER_ROW, self.danger)

    def set_values(self, settings: UserSettings) -> None:
        self.warning.setValue(int(settings.cache_space_warning_percent))
        self.danger.setValue(int(settings.cache_space_danger_percent))

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {
            "cache_space_warning_percent": self.warning.value(),
            "cache_space_danger_percent": self.danger.value(),
        }

    def field_widgets(self) -> dict[str, QWidget]:
        return {
            "cache_space_warning_percent": self.warning,
            "cache_space_danger_percent": self.danger,
        }


__all__ = [
    "DANGER_ROW",
    "ROW_LABELS",
    "WARNING_ROW",
    "CacheRetentionSettingsGroup",
    "CacheSpaceSettingsGroup",
]
