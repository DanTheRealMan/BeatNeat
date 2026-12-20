"""Settings > Library: the fingerprint identity check and the fingerprint alignment window,
below the reviewed-cover and Full Auto hold rows (``ui/rereview_settings.py``).

A file can carry another act's recording under wrong tags (for example a file tagged as Tool's
"Schism" or Blue Oyster Cult's "Reaper" whose audio is another act's), and copies of one
recording can have lead-ins that differ by up to 50 seconds, beyond a 10-second alignment:

* Fingerprint names another act (``identity_fingerprint_conflict``): hold for a listen, research
  the fingerprint's identity first, or follow the tags;
* Fingerprint alignment window (``fingerprint_alignment_max_seconds``, 10-90 s).

Each row's info button and search text come from its settings-reference row and its informational
(``ui/setting_details/research_0794b.py``).
"""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtWidgets import QComboBox, QFormLayout, QSpinBox

from beatneat.config import UserSettings
from beatneat.ui.settings_workspace import set_search_terms

CONFLICT_CHOICES: Final[tuple[tuple[str, str], ...]] = (
    ("Hold it for a listen · Recommended", "hold_for_listen"),
    ("Research the fingerprint's identity first", "fingerprint_identity"),
    ("Follow the tags", "tags"),
)
ROW_LABELS: Final[dict[str, str]] = {
    "identity_fingerprint_conflict": "Fingerprint names another act",
    "fingerprint_alignment_max_seconds": "Fingerprint alignment window",
}


class FingerprintIdentitySettingsGroup:
    """Build, load and read the fingerprint identity and alignment rows of a Settings form."""

    def __init__(self, settings: UserSettings) -> None:
        self.conflict = QComboBox()
        self.conflict.setObjectName("identityFingerprintConflictComboBox")
        self.conflict.setAccessibleName(
            "What happens when the file's AcoustID match names another act's recording than its "
            "tags"
        )
        for label, value in CONFLICT_CHOICES:
            self.conflict.addItem(label, value)
        set_search_terms(
            self.conflict, "AcoustID", "identity", "fingerprint", "wrong tags", "Schism"
        )
        self.alignment = QSpinBox()
        self.alignment.setObjectName("fingerprintAlignmentMaxSecondsSpinBox")
        self.alignment.setAccessibleName(
            "Seconds either way two copies' fingerprints are aligned for the twin and hold checks"
        )
        self.alignment.setRange(10, 90)
        self.alignment.setSuffix(" s")
        set_search_terms(self.alignment, "fingerprint", "alignment", "offset", "lead-in", "twin")
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(ROW_LABELS["identity_fingerprint_conflict"], self.conflict)
        form.addRow(ROW_LABELS["fingerprint_alignment_max_seconds"], self.alignment)

    def set_values(self, settings: UserSettings) -> None:
        self.conflict.setCurrentIndex(
            max(self.conflict.findData(settings.identity_fingerprint_conflict), 0)
        )
        self.alignment.setValue(settings.fingerprint_alignment_max_seconds)

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {
            "identity_fingerprint_conflict": str(self.conflict.currentData()),
            "fingerprint_alignment_max_seconds": self.alignment.value(),
        }


__all__ = ["ROW_LABELS", "FingerprintIdentitySettingsGroup"]
