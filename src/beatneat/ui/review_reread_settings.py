"""Settings > Appearance: when Review reads its whole queue again after changes (0.8.37).

Since 0.8.36 a change in Review (an approval, an Apply, a removal) reads only the rows of the files
it changed again and patches them in; the whole queue is read again once no further change came
for a while, so what a change touched beyond the files it named (an album's covers, a sibling's
proposal) shows too. That pause was a fixed 30 seconds; it is the setting
``review_queue_reread_seconds`` now (5 to 600 seconds, 30 by default). Its info button and search
text come from its settings-reference row and its informational
(``ui/setting_details/review_evidence.py``).
"""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtWidgets import QFormLayout, QSpinBox, QWidget

from beatneat.config import UserSettings
from beatneat.ui.settings_workspace import set_search_terms

FIELD: Final = "review_queue_reread_seconds"
ROW: Final = "Reread Review's whole queue after"
ROW_LABELS: Final[dict[str, str]] = {FIELD: ROW}
_TERMS: Final = ("review", "queue", "reread", "refresh", "pause", "requeue", "rows", "wait")


class ReviewRereadSettingsGroup:
    """Build, load and read the one row."""

    def __init__(self, settings: UserSettings) -> None:
        self.seconds = QSpinBox()
        self.seconds.setObjectName("reviewQueueRereadSpinBox")
        self.seconds.setAccessibleName(
            "How long Review waits after the last change before it reads its whole queue again"
        )
        self.seconds.setRange(5, 600)
        self.seconds.setSingleStep(5)
        self.seconds.setSuffix(" s")
        set_search_terms(self.seconds, *_TERMS)
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(ROW, self.seconds)

    def set_values(self, settings: UserSettings) -> None:
        self.seconds.setValue(int(settings.review_queue_reread_seconds))

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {FIELD: self.seconds.value()}

    def field_widgets(self) -> dict[str, QWidget]:
        return {FIELD: self.seconds}


__all__ = ["FIELD", "ROW", "ROW_LABELS", "ReviewRereadSettingsGroup"]
