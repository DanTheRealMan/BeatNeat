"""Settings rows for values that match their approval (0.8.x, unreleased; part C).

* Settings > Automation > Full Auto, below Moderate evidence: the kept album's follow-up
  after an identity-only write (``kept_release_follow_up``).
* Settings > Library and scanning > Formats, below the MPEG Layer II rows: files whose content is
  another format than their extension (``content_mismatch_files``).

Each row's tooltip, info button and search text come from its settings-reference summary and its
informational (``ui/setting_details/values_approval.py``).
"""

from __future__ import annotations

from typing import Final

from PySide6.QtWidgets import QFormLayout

from beatneat.ui.album_choice_settings import _Row
from beatneat.ui.v0795_settings import _ComboRows

FULL_AUTO_ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "kept_release_follow_up",
        "Kept album after an identity-only write",
        "keptReleaseFollowUpComboBox",
        "What happens to a proposal's album Full Auto kept while writing the title and artist",
        (
            ("Send its proposal back to Review · Recommended", "review"),
            ("List it in the audit only", "audit_only"),
        ),
        terms=("kept album", "identity only", "compilation", "Various Artists", "approval"),
    ),
)
LIBRARY_ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "content_mismatch_files",
        "Files named as another format",
        "contentMismatchFilesComboBox",
        "Whether a file whose content is another format than its extension is renamed",
        (
            ("Rename to its content's extension · Recommended", "rename"),
            ("Leave it as it is", "leave"),
        ),
        terms=("AAC", "MP4", ".m4a", "extension", "content mismatch", "rename"),
    ),
)
ROW_LABELS: Final[dict[str, str]] = {
    row.field: row.label for row in (*FULL_AUTO_ROWS, *LIBRARY_ROWS)
}


class V08XCSettingsGroup(_ComboRows):
    """Build, load and read the Full Auto and Formats rows of the Library form."""

    rows = (*FULL_AUTO_ROWS, *LIBRARY_ROWS)

    def add_full_auto_rows(self, form: QFormLayout) -> None:
        self._add_ordered_rows(form, FULL_AUTO_ROWS)

    def add_library_rows(self, form: QFormLayout) -> None:
        self._add_ordered_rows(form, LIBRARY_ROWS)


__all__ = ["FULL_AUTO_ROWS", "LIBRARY_ROWS", "ROW_LABELS", "V08XCSettingsGroup"]
