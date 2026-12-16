"""Settings rows of 0.8.37 part LA: punctuation research adds, hidden folders, former folders.

* Settings > Tags and names (the Naming tab's form, placed by ``ui/settings_layout.py``):
  ``research_punctuation`` (research's typographic marks in titles and
  albums are written as plain ASCII marks unless the file uses them) and ``hidden_folders``
  (a write moves a file out of a hidden folder into its visible
  spelling, off by default).
* Settings > Integrations > Plex: ``plex_rescan_former_folders`` (after a write moved
  files to other folders, Plex scans the folders they left too).

Each row's tooltip, info button and search text come from its settings-reference summary and its
informational (``ui/setting_details/v0837la.py``).
"""

from __future__ import annotations

from typing import Final, cast

from PySide6.QtWidgets import QFormLayout

from beatneat.ui.album_choice_settings import _Row
from beatneat.ui.settings_editor_rows import ScalarSettingRow, ScalarSettingsEditors
from beatneat.ui.wrapping_check_box import WrappingCheckBox

NAMING_ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "research_punctuation",
        "Punctuation research adds",
        "researchPunctuationComboBox",
        "How research's typographic marks in titles and albums are written",
        (
            ("Plain marks · Recommended", "plain"),
            ("Research's marks", "research_marks"),
        ),
        terms=("hyphen", "apostrophe", "U+2010", "typographic", "ASCII", "dash", "quotes"),
    ),
    _Row(
        "hidden_folders",
        "Hidden folders",
        "hiddenFoldersComboBox",
        "Whether a write moves a file out of a folder whose name starts with a dot",
        (
            ("Keep them · Recommended", "keep"),
            ("Make them visible", "make_visible"),
        ),
        terms=("hidden", "dot folder", "leading dot", "visible", "rename folder"),
    ),
)
FORMER_FOLDERS_FIELD: Final = "plex_rescan_former_folders"
FORMER_FOLDERS_LABEL: Final = "Scan the folders moved files left"
FORMER_FOLDERS_OBJECT: Final = "plexRescanFormerFoldersCheckBox"
ROW_LABELS: Final[dict[str, str]] = {
    **{row.field: row.label for row in NAMING_ROWS},
    FORMER_FOLDERS_FIELD: FORMER_FOLDERS_LABEL,
}


_FORMER_FOLDERS_ROW = ScalarSettingRow(
    FORMER_FOLDERS_FIELD,
    FORMER_FOLDERS_LABEL,
    FORMER_FOLDERS_OBJECT,
    "Ask Plex to scan the folders files left when a write moved them",
    "switch",
    text="Ask Plex to scan them after the sync",
    terms=("former folder", "old item", "playlist", "rescan"),
)


class V0837LASettingsGroup(ScalarSettingsEditors):
    """Punctuation, hidden-folder and former-folder preferences."""

    rows = (
        *(ScalarSettingRow.from_choice_or_number(row) for row in NAMING_ROWS),
        _FORMER_FOLDERS_ROW,
    )

    @property
    def former_folders(self) -> WrappingCheckBox:
        return cast(WrappingCheckBox, self.controls[FORMER_FOLDERS_FIELD])

    def add_naming_rows(self, form: QFormLayout) -> None:
        self._add_ordered_rows(form, NAMING_ROWS)

    def add_plex_rows(self, form: QFormLayout) -> None:
        self._add_ordered_rows(form, (_FORMER_FOLDERS_ROW,))


__all__ = [
    "FORMER_FOLDERS_FIELD",
    "FORMER_FOLDERS_LABEL",
    "FORMER_FOLDERS_OBJECT",
    "NAMING_ROWS",
    "ROW_LABELS",
    "V0837LASettingsGroup",
]
