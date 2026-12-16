"""Settings > Audio and formats > Damaged and unsupported files: the Full decode check's rows
(0.8.37 part RP).

* Full decode check: sensitivity (``decode_verify_sensitivity``): how its findings are judged;
* Full decode check: damaged files (``decode_verify_damaged_files``): held from automatic writes or
  only listed;
* Full decode check: files decoded at once (``decode_verify_workers``, machine-local);
* Full decode check: pause on a network share (``decode_verify_share_pause_ms``, machine-local).

The rows' info buttons and search text come from their settings-reference rows and their
informationals (``ui/setting_details/decode_verify.py``).
"""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtWidgets import QComboBox, QFormLayout, QSpinBox, QWidget

from beatneat.config import UserSettings
from beatneat.ui.settings_workspace import set_search_terms

SENSITIVITY_ROW: Final = "Full decode check: sensitivity"
DAMAGED_ROW: Final = "Full decode check: damaged files"
WORKERS_ROW: Final = "Full decode check: files decoded at once"
PAUSE_ROW: Final = "Full decode check: pause on a network share"
SENSITIVITY_CHOICES: Final = (
    ("Strict", "strict"),
    ("Standard · Recommended", "standard"),
    ("Lenient", "lenient"),
)
DAMAGED_CHOICES: Final = (
    ("Hold for manual review · Recommended", "hold"),
    ("List only", "list"),
)
ROW_LABELS: Final[dict[str, str]] = {
    "decode_verify_sensitivity": SENSITIVITY_ROW,
    "decode_verify_damaged_files": DAMAGED_ROW,
    "decode_verify_workers": WORKERS_ROW,
    "decode_verify_share_pause_ms": PAUSE_ROW,
}


class DecodeVerifySettingsGroup:
    """Build, load and read the Full decode check's rows."""

    def __init__(self, settings: UserSettings) -> None:
        self.sensitivity = QComboBox()
        for label, value in SENSITIVITY_CHOICES:
            self.sensitivity.addItem(label, value)
        self.sensitivity.setObjectName("decodeVerifySensitivityComboBox")
        self.sensitivity.setAccessibleName("How the Full decode check judges what it finds")
        set_search_terms(self.sensitivity, "full decode", "verify", "damaged", "md5", "flac")
        self.damaged = QComboBox()
        for label, value in DAMAGED_CHOICES:
            self.damaged.addItem(label, value)
        self.damaged.setObjectName("decodeVerifyDamagedFilesComboBox")
        self.damaged.setAccessibleName(
            "Whether files the Full decode check found damaged are held from automatic writes"
        )
        set_search_terms(self.damaged, "full decode", "damaged sources", "hold", "full auto")
        self.workers = QSpinBox()
        self.workers.setObjectName("decodeVerifyWorkersSpinBox")
        self.workers.setAccessibleName("How many files the Full decode check decodes at once")
        self.workers.setRange(1, 16)
        self.workers.setSuffix(" files")
        set_search_terms(self.workers, "full decode", "parallel", "worker", "network share")
        self.pause = QSpinBox()
        self.pause.setObjectName("decodeVerifySharePauseSpinBox")
        self.pause.setAccessibleName(
            "The pause after each file the Full decode check reads from a network share"
        )
        self.pause.setRange(0, 5000)
        self.pause.setSingleStep(50)
        self.pause.setSuffix(" ms")
        set_search_terms(self.pause, "full decode", "pacing", "network share", "nas")
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(SENSITIVITY_ROW, self.sensitivity)
        form.addRow(DAMAGED_ROW, self.damaged)
        form.addRow(WORKERS_ROW, self.workers)
        form.addRow(PAUSE_ROW, self.pause)

    def set_values(self, settings: UserSettings) -> None:
        self.sensitivity.setCurrentIndex(
            max(self.sensitivity.findData(settings.decode_verify_sensitivity), 0)
        )
        self.damaged.setCurrentIndex(
            max(self.damaged.findData(settings.decode_verify_damaged_files), 0)
        )
        self.workers.setValue(settings.decode_verify_workers)
        self.pause.setValue(settings.decode_verify_share_pause_ms)

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {
            "decode_verify_sensitivity": str(self.sensitivity.currentData()),
            "decode_verify_damaged_files": str(self.damaged.currentData()),
            "decode_verify_workers": self.workers.value(),
            "decode_verify_share_pause_ms": self.pause.value(),
        }

    def field_widgets(self) -> dict[str, QWidget]:
        return {
            "decode_verify_sensitivity": self.sensitivity,
            "decode_verify_damaged_files": self.damaged,
            "decode_verify_workers": self.workers,
            "decode_verify_share_pause_ms": self.pause,
        }


__all__ = [
    "DAMAGED_CHOICES",
    "ROW_LABELS",
    "SENSITIVITY_CHOICES",
    "DecodeVerifySettingsGroup",
]
