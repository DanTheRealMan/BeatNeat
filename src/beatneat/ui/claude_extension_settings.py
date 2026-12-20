"""Settings > Automation > Automation access: save BeatNeat for the Claude app (0.9.2).

The row beside the playback token saves ``BeatNeat.mcpb`` (``automation/claude_extension.py``). It
holds no setting. The person installs the file in the Claude app, whose settings BeatNeat leaves
alone.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

from PySide6.QtWidgets import QFileDialog, QFormLayout, QHBoxLayout, QLabel, QPushButton, QWidget

from beatneat.automation import claude_extension
from beatneat.ui import review_messages as words
from beatneat.ui.settings_workspace import set_search_terms

ROW_LABEL: Final = words.CLAUDEPLAY_ROW.text
EXPLANATION: Final = words.CLAUDEPLAY_EXPLANATION.text


def _reason(error: Exception) -> str:
    detail = str(error)
    for known in (words.CLAUDEPLAY_SUFFIX, words.CLAUDEPLAY_ICON):
        if detail == known.text:
            return known()
    if isinstance(error, OSError) and error.__cause__ is not None:
        cause = str(error.__cause__)
        if detail == words.CLAUDEPLAY_ERROR.text.format(detail=cause):
            return words.CLAUDEPLAY_ERROR(detail=cause)
    return detail


class ClaudeExtensionRow:
    """What the extension is for, or how saving it went, and the button that saves it."""

    def __init__(self) -> None:
        self.actions = QWidget()
        self.actions.setObjectName("claudeExtensionActions")
        layout = QHBoxLayout(self.actions)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.status = QLabel(words.CLAUDEPLAY_EXPLANATION())
        self.status.setObjectName("claudeExtensionStatus")
        self.status.setAccessibleName(words.CLAUDEPLAY_ROW())
        self.status.setWordWrap(True)
        set_search_terms(
            self.status,
            "Claude",
            "extension",
            "mcpb",
            "MCP",
            "playback",
            "bridge",
            ROW_LABEL,
            words.CLAUDEPLAY_ROW(),
            words.CLAUDEPLAY_SAVE(),
        )
        layout.addWidget(self.status, 1)
        self.save_button = QPushButton(words.CLAUDEPLAY_SAVE())
        self.save_button.setObjectName("saveClaudeExtensionButton")
        self.save_button.setToolTip(words.CLAUDEPLAY_TIP())
        self.save_button.clicked.connect(self._save)
        layout.addWidget(self.save_button)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(words.CLAUDEPLAY_ROW(), self.actions)

    def _save(self) -> None:
        chosen, _kind = QFileDialog.getSaveFileName(
            self.actions,
            words.CLAUDEPLAY_TITLE(),
            claude_extension.PACKAGE_NAME,
            words.CLAUDEPLAY_FILTER(pattern="*.mcpb"),
        )
        if not chosen:
            return
        try:
            saved = claude_extension.save(Path(chosen))
        except (OSError, RuntimeError, ValueError) as exc:
            self.status.setText(words.CLAUDEPLAY_FAILED(reason=_reason(exc)))
        else:
            self.status.setText(
                words.CLAUDEPLAY_SAVED(name=saved.name, steps=words.CLAUDEPLAY_STEPS())
            )
