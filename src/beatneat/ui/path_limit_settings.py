"""Settings > Naming: the renderer's file-name limits and the full-path limit.

A rendered file name is at most ``filename_max_characters`` characters and
``filename_max_utf8_bytes`` UTF-8 bytes (a kept current name is the file's own). Every derived
copy a write creates beside a file (its staged copy, an Undo's copy, a rollback copy) bounds its
own name, so these limits only shape the visible names. ``path_length_limit``
chooses the full-path limit write readiness checks every path a write would create against and
rendered paths are kept within: ``auto`` (this process's Windows long-path support),
``windows_max_path`` (always 259 characters) or ``long_paths`` (none).

0.8.x (unreleased): ``over_long_paths`` says what a write does with a file whose current path is
too long to keep: ``shorten`` (rename it to its standard name shortened to fit, the default) or
``skip`` (leave it and skip it with a reason).
"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QComboBox, QFormLayout, QSpinBox

from beatneat.config import UserSettings

_PATH_LIMIT_CHOICES = (
    ("Automatic: this computer's long-path support", "auto"),
    ("Windows 260-character paths (MAX_PATH)", "windows_max_path"),
    ("Long paths (no full-path limit)", "long_paths"),
)
OVER_LONG_CHOICES = (
    ("Shorten the name to fit · Recommended", "shorten"),
    ("Leave it and skip the file", "skip"),
)


class PathLimitSettingsGroup:
    """Build, load and read the file-name and path-limit rows of the Naming settings form."""

    def __init__(self, settings: UserSettings) -> None:
        self.max_characters = QSpinBox()
        self.max_characters.setObjectName("filenameMaxCharactersSpinBox")
        self.max_characters.setAccessibleName("Longest rendered file name in characters")
        self.max_characters.setRange(32, 255)
        self.max_characters.setSuffix(" characters")
        self.max_characters.setToolTip(
            "The longest file name the naming template renders, in characters. Longer titles "
            "and artists are shortened in the name only, at a word break when possible; the "
            "tags keep every character. A kept current file name is never shortened (unless its "
            "path is too long to keep: see Paths too long to write). Default "
            "180."
        )
        self.max_bytes = QSpinBox()
        self.max_bytes.setObjectName("filenameMaxUtf8BytesSpinBox")
        self.max_bytes.setAccessibleName("Longest rendered file name in UTF-8 bytes")
        self.max_bytes.setRange(64, 255)
        self.max_bytes.setSuffix(" bytes")
        self.max_bytes.setToolTip(
            "The same limit in UTF-8 bytes, which Linux file systems (a QNAP or Synology NAS "
            "behind an SMB share) count: 255 per name. A character such as \u2019 or \u2044 "
            "takes three bytes, so a 176-character name can be 190 bytes. Default 255."
        )
        self.path_limit = QComboBox()
        self.path_limit.setObjectName("pathLengthLimitComboBox")
        self.path_limit.setAccessibleName("Full path limit for files a write creates")
        for label, value in _PATH_LIMIT_CHOICES:
            self.path_limit.addItem(label, value)
        self.path_limit.setToolTip(
            "Write readiness refuses a file before a batch starts when its new name, its "
            "staged copy, its backup or its rollback or Undo copies would be too long for the "
            "file system, so one file can no longer roll a batch back. Automatic checks 259 "
            "characters only when Windows long paths are off for BeatNeat; choose Windows "
            "260-character paths to keep every path usable by programs without long-path "
            "support."
        )
        self.over_long = QComboBox()
        self.over_long.setObjectName("overLongPathsComboBox")
        self.over_long.setAccessibleName("Paths too long to write")
        for label, value in OVER_LONG_CHOICES:
            self.over_long.addItem(label, value)
        self.over_long.setToolTip(
            "A file whose path is over 240 characters below the library root cannot be kept "
            "where it is by a write. Shorten the name to fit renames it to its standard name, "
            "shortened at a word break, in the same write with its backup and Undo; Leave it "
            "and skip the file writes the rest and lists it with the reason."
        )
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow("Longest file name", self.max_characters)
        form.addRow("Longest file name (bytes)", self.max_bytes)
        form.addRow("Full path limit", self.path_limit)
        form.addRow("Paths too long to write", self.over_long)

    def set_values(self, settings: UserSettings) -> None:
        self.max_characters.setValue(settings.filename_max_characters)
        self.max_bytes.setValue(settings.filename_max_utf8_bytes)
        index = self.path_limit.findData(settings.path_length_limit)
        self.path_limit.setCurrentIndex(max(index, 0))
        self.over_long.setCurrentIndex(max(self.over_long.findData(settings.over_long_paths), 0))

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {
            "filename_max_characters": self.max_characters.value(),
            "filename_max_utf8_bytes": self.max_bytes.value(),
            "path_length_limit": self.path_limit.currentData(),
            "over_long_paths": self.over_long.currentData(),
        }
