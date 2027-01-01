"""Present native tags, keeping mixed, empty and deliberately removed fields distinct."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from functools import partial
from pathlib import Path
from threading import Event
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QCheckBox, QGridLayout, QLabel, QLineEdit, QPushButton, QWidget

from beatneat.application.metadata_mutation import MetadataMutationError, checked_source_status
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.audio.tag_editor import read_form_tags
from beatneat.automation.tag_editor import MAX_TAG_BATCH
from beatneat.db.repositories import InventoryRecord
from beatneat.domain.tag_editor import (
    MULTI_VALUE_FIELDS,
    TagValue,
    tag_position_value,
    validate_tag_date,
)
from beatneat.ui import messages_pages as msg
from beatneat.ui.local_suggestions import tag_pickers
from beatneat.ui.service_task import Progress

type Common = dict[str, TagValue | None]
type Reader = Callable[[Progress, Event], Common]

LABELS = {
    "title": msg.LIBRARY_EDIT_TITLE,
    "artist": msg.LIBRARY_EDIT_ARTIST,
    "album": msg.LIBRARY_EDIT_ALBUM,
    "album_artist": msg.LIBRARY_EDIT_ALBUM_ARTIST,
    "date": msg.LIBRARY_EDIT_DATE,
    "track_number": msg.LIBRARY_EDIT_TRACK,
    "track_total": msg.LIBRARY_EDIT_TRACK_TOTAL,
    "disc_number": msg.LIBRARY_EDIT_DISC,
    "disc_total": msg.LIBRARY_EDIT_DISC_TOTAL,
    "genre": msg.LIBRARY_EDIT_GENRE,
    "composer": msg.LIBRARY_EDIT_COMPOSER,
    "comment": msg.LIBRARY_EDIT_COMMENT,
}


def read_selection(
    tracks: Sequence[tuple[int, Path]],
    lookup: Callable[[Sequence[int]], Mapping[int, InventoryRecord]],
    progress: Progress,
    cancel: Event,
) -> Common:
    """Stream every selected song, closing the database before doing any file I/O."""
    common: Common = {}
    last = 0.0
    for offset in range(0, len(tracks), MAX_TAG_BATCH):
        chunk = tracks[offset : offset + MAX_TAG_BATCH]
        records = lookup([key for key, _ in chunk])
        for index, (key, path) in enumerate(chunk, offset):
            if cancel.is_set():
                return {}
            if (now := time.monotonic()) - last >= 0.15:
                progress(index, len(tracks), path.name)
                last = now
            record = records.get(key)
            if record is None or record.path != path:
                raise ValueError(msg.LIBRARY_EDIT_CHANGED(name=path.name))
            try:
                before = checked_source_status(path)
                if (before.st_size, before.st_mtime_ns) != (
                    record.size_bytes,
                    record.modified_time_ns,
                ):
                    raise ValueError(msg.LIBRARY_EDIT_CHANGED(name=path.name))
                values = read_form_tags(path)
                after = checked_source_status(path)
            except (OSError, MetadataMutationError, ID3WriteError) as exc:
                raise ValueError(msg.LIBRARY_EDIT_MISSING(name=path.name)) from exc
            if (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns) != (
                before.st_dev,
                before.st_ino,
                before.st_size,
                before.st_mtime_ns,
            ):
                raise ValueError(msg.LIBRARY_EDIT_CHANGED(name=path.name))
            for field in LABELS:
                value = values.get(field, ())
                common[field] = value if index == 0 or common[field] == value else None
    return common


class TagForm(QWidget):
    changed = Signal()

    def __init__(self, count: int, parent: QWidget) -> None:
        super().__init__(parent)
        self.inputs: dict[str, QLineEdit] = {}
        self.errors: dict[str, QLabel] = {}
        self.resets: dict[str, QPushButton] = {}
        self._initial: dict[str, str] = {}
        self._mixed: set[str] = set()
        self._dirty: set[str] = set()
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setColumnStretch(1, 2)
        grid.setColumnStretch(4, 1)
        self.number = QCheckBox(msg.LIBRARY_EDIT_NUMBER(n=count), self)
        self.number.setMinimumHeight(24)
        self.number.setVisible(1 < count <= MAX_TAG_BATCH)
        self.number.toggled.connect(self._numbering)
        row = 0
        for field, message in LABELS.items():
            label = message()
            edit = QLineEdit(self)
            edit.setAccessibleName(label)
            edit.setObjectName("editTag_" + field)
            edit.setMinimumHeight(26)
            edit.setMaxLength(65536)
            self.inputs[field] = edit
            caption = QLabel(msg.LIBRARY_EDIT_OF() if field.endswith("_total") else label, self)
            caption.setBuddy(edit)
            if field.endswith("_total"):
                grid.addWidget(caption, row, 3)
                grid.addWidget(edit, row, 4)
            else:
                grid.addWidget(caption, row, 0)
                grid.addWidget(edit, row, 1, 1, 1 if field.endswith("_number") else 4)
            if field == "comment":
                edit.setReadOnly(True)
                edit.setToolTip(msg.LIBRARY_EDIT_READ_ONLY())
                edit.setAccessibleDescription(edit.toolTip())
                grid.addWidget(QLabel(msg.LIBRARY_EDIT_READ_ONLY(), self), row + 1, 1, 1, 5)
                break
            error = QLabel(self)
            error.setWordWrap(True)
            error.setTextFormat(Qt.TextFormat.PlainText)
            error.hide()
            self.errors[field] = error
            grid.addWidget(
                error,
                row + 1,
                4 if field.endswith("_total") else 1,
                1,
                2 if field.endswith(("_total", "_number")) else 5,
            )
            reset = QPushButton(self)
            reset.setMinimumWidth(
                reset.fontMetrics().horizontalAdvance(msg.LIBRARY_EDIT_RESET()) + 36
            )
            reset.setMinimumHeight(24)
            reset.setAutoDefault(False)
            reset.clicked.connect(partial(self._toggle, field))
            self.resets[field] = reset
            grid.addWidget(reset, row, 2 if field.endswith("_number") else 5)
            edit.textChanged.connect(partial(self._mark, field))
            if field.endswith("_number"):
                continue
            row += 2
            if field == "track_total" and count > 1:
                grid.addWidget(self.number, row, 1, 1, 5)
                if count > MAX_TAG_BATCH:
                    note = QLabel(msg.LIBRARY_EDIT_NUMBER_LIMIT(n=MAX_TAG_BATCH), self)
                    note.setWordWrap(True)
                    grid.addWidget(note, row, 1, 1, 5)
                row += 1
        note = QLabel(msg.LIBRARY_EDIT_MULTI(), self)
        note.setWordWrap(True)
        grid.addWidget(note, row + 2, 1, 1, 5)
        QWidget.setTabOrder(self.inputs["track_total"], self.number)
        QWidget.setTabOrder(self.number, self.inputs["disc_number"])
        tag_pickers(self.inputs)
        self.load({})

    def load(self, values: Common) -> None:
        self._mixed = {key for key, value in values.items() if value is None}
        self._dirty.clear()
        for key, edit in self.inputs.items():
            text = "; ".join(values.get(key) or ())
            self._initial[key] = text
            edit.setPlaceholderText(msg.LIBRARY_EDIT_DIFFERENT() if key in self._mixed else "")
            edit.setText(text)
            edit.setCursorPosition(0)
            if key in self.resets:
                self._decorate(key)

    def _numbering(self, checked: bool) -> None:
        self.inputs["track_number"].setEnabled(not checked)
        self.resets["track_number"].setEnabled(not checked)
        self._decorate("track_number")
        self.changed.emit()

    def _toggle(self, key: str) -> None:
        if key in self._dirty:
            self.inputs[key].setText(self._initial[key])
            self._dirty.discard(key)
        else:
            self._dirty.add(key)
        self._decorate(key)
        self.changed.emit()

    def _mark(self, key: str, text: str) -> None:
        if text != self._initial[key] or key in self._mixed:
            self._dirty.add(key)
        else:
            self._dirty.discard(key)
        self._decorate(key)
        self.changed.emit()

    def _decorate(self, key: str) -> None:
        dirty = key in self._dirty
        label = LABELS[key]()
        button = self.resets[key]
        button.setVisible(dirty or key in self._mixed)
        button.setText(msg.LIBRARY_EDIT_RESET() if dirty else msg.LIBRARY_EDIT_REMOVE())
        tip = (msg.LIBRARY_EDIT_RESET_FIELD if dirty else msg.LIBRARY_EDIT_CLEAR)(field=label)
        button.setAccessibleName(tip)
        button.setToolTip(tip)
        edit = self.inputs[key]
        edit.setPlaceholderText(
            msg.LIBRARY_EDIT_CLEAR(field=label)
            if dirty and not edit.text()
            else msg.LIBRARY_EDIT_DIFFERENT()
            if key in self._mixed
            else ""
        )
        font = edit.font()
        font.setBold(dirty)
        edit.setFont(font)
        reason = self._validation_error(key, edit.text()) if dirty else ""
        edit.setAccessibleDescription(reason)
        error = self.errors[key]
        error.setText(reason)
        error.setVisible(bool(reason))

    def _validation_error(self, key: str, value: str) -> str:
        """Validate the entered value. An empty field requests removal."""
        if not value or (key == "track_number" and self.number.isChecked()):
            return ""
        try:
            if key == "date":
                validate_tag_date(value)
            elif key.endswith(("_number", "_total")):
                tag_position_value(key, value)
            elif any(
                not part.strip()
                for part in (value.split(";") if key in MULTI_VALUE_FIELDS else [value])
            ):
                return msg.LIBRARY_EDIT_BLANK()
        except ValueError:
            return msg.LIBRARY_EDIT_BAD_DATE() if key == "date" else msg.LIBRARY_EDIT_POSITION()
        return ""

    def valid(self) -> bool:
        return not any(error.text() for error in self.errors.values())

    def dirty(self) -> bool:
        return bool(self._dirty) or self.number.isChecked()

    def tag_actions(self) -> list[dict[str, Any]]:
        actions = []
        for key, edit in self.inputs.items():
            if key not in self._dirty or (key == "track_number" and self.number.isChecked()):
                continue
            text = edit.text()
            value: str | list[str] | None = text or None
            if key in MULTI_VALUE_FIELDS and ";" in text:
                value = [part.strip() for part in text.split(";")]
            actions.append({"action": "set", "field": key, "value": value})
        return actions
