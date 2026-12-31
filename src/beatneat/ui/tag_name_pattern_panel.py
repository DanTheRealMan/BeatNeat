"""The tag editor's name patterns and their live, read-only matches."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Signal, Slot
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.domain.tag_editor import TAG_FIELDS
from beatneat.domain.tag_names import (
    MAX_NAME_PATTERN,
    NAME_PATTERN_PRESETS,
    TagNameNoMatch,
    TagNamePattern,
    name_pattern_field,
)
from beatneat.ui import messages_pages as msg


def tag_field_label(field: str) -> str:
    return "BPM" if field == "bpm" else field.replace("_", " ").capitalize()


class TagNamePatternPanel(QWidget):
    changed = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        layout.addLayout(form)

        self.preset = QComboBox(self)
        self.preset.setObjectName("tagEditorNamePreset")
        self.preset.setAccessibleName("Name pattern preset")
        self.preset.setMinimumHeight(24)
        self.patterns = (
            *NAME_PATTERN_PRESETS,
            (msg.LIBRARY_EDIT_PATTERN(), "{tracknumber} {title}", None),
        )
        for index, (label, _file, _folders) in enumerate(self.patterns):
            self.preset.addItem(label, index)
        self.preset.addItem("Custom", "custom")
        form.addRow("&Pattern", self.preset)

        self.file = self._pattern_input("tagEditorFilePattern", "File name pattern")
        self.folders = self._pattern_input("tagEditorFolderPattern", "Folder pattern")
        self.folders.setPlaceholderText("Optional")
        self._insert_target = self.file
        form.addRow("&File name", self.file)
        form.addRow("F&olders", self.folders)

        self.fields = QComboBox(self)
        self.fields.setAccessibleName("Replacement field to insert")
        self.fields.setMinimumHeight(24)
        for field in sorted(TAG_FIELDS, key=tag_field_label):
            self.fields.addItem(tag_field_label(field), name_pattern_field(field))
        self.insert_button = QPushButton("Insert field", self)
        self.insert_button.setAutoDefault(False)
        self.insert_button.setMinimumHeight(24)
        self.insert_button.clicked.connect(self._insert)
        choices = QHBoxLayout()
        choices.addWidget(self.fields, 1)
        choices.addWidget(self.insert_button)
        form.addRow(choices)

        self.matches = QPlainTextEdit(self)
        self.matches.setObjectName("tagEditorNameMatches")
        self.matches.setAccessibleName("Live name matches and their sources")
        self.matches.setReadOnly(True)
        self.matches.setMaximumHeight(115)
        layout.addWidget(self.matches)

        self._select_preset()
        self.preset.currentIndexChanged.connect(self._select_preset)
        self.file.textChanged.connect(self.changed)
        self.folders.textChanged.connect(self.changed)

    def _pattern_input(self, name: str, label: str) -> QLineEdit:
        line = QLineEdit(self)
        line.setObjectName(name)
        line.setAccessibleName(label)
        line.setMaxLength(MAX_NAME_PATTERN)
        line.setMinimumHeight(24)
        line.installEventFilter(self)
        return line

    def arguments(self) -> dict[str, str | None]:
        return {"file_pattern": self.file.text(), "folder_pattern": self.folders.text() or None}

    def suggest(self, paths: Sequence[Path]) -> None:
        """Only suggest a common file pattern. Folder depth needs the service's root check."""
        if not paths:
            return
        best = (-1, -1)
        choice = 0
        for index, (_label, file, folders) in enumerate(self.patterns):
            if folders:
                continue
            pattern = TagNamePattern.compile(file)
            matches = 0
            for path in paths:
                try:
                    pattern.match(path, path.parent)
                except TagNameNoMatch:
                    continue
                matches += 1
            score = (int(file != "{title}" and matches > 0), matches)
            if score > best:
                best, choice = score, index
        self.preset.setCurrentIndex(choice)

    @Slot()
    def _select_preset(self) -> None:
        index = self.preset.currentData()
        custom = index == "custom"
        self.file.setReadOnly(not custom)
        self.folders.setReadOnly(not custom)
        self.fields.setVisible(custom)
        self.insert_button.setVisible(custom)
        if isinstance(index, int):
            _label, file, folders = self.patterns[index]
            self.file.setText(file)
            self.folders.setText(folders or "")
        self.changed.emit()

    @Slot()
    def _insert(self) -> None:
        self._insert_target.insert("{" + str(self.fields.currentData()) + "}")
        self._insert_target.setFocus()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.FocusIn and isinstance(watched, QLineEdit):
            self._insert_target = watched
        return super().eventFilter(watched, event)
