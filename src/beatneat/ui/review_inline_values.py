"""Edit a selected proposal in its Proposed cells before a manual approval."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import partial
from itertools import pairwise
from typing import cast

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QWidget,
)

from beatneat.db.review_repository import ReviewDecisionTarget
from beatneat.domain.cleared_fields import CLEARABLE_FIELDS
from beatneat.ui.local_suggestions import tag_pickers
from beatneat.ui.review_removals import removed

_POSITION = re.compile(r"([1-9][0-9]{0,3})(?:\s*(?:of|/)\s*([1-9][0-9]{0,3}))?")


@dataclass(frozen=True, slots=True)
class InlineApprovalValues:
    note: str
    text: dict[str, str]
    numbers: dict[str, int]
    clear: tuple[str, ...]


class ReviewInlineValues(QObject):
    changed = Signal()
    canceled = Signal()

    def __init__(self, fields: Mapping[str, tuple[QLabel, QCheckBox]], *, parent: QObject) -> None:
        super().__init__(parent)
        self.target: ReviewDecisionTarget | None = None
        self._fields = fields
        self._entries: dict[str, QLineEdit] = {}
        self._original: dict[str, str] = {}
        self._cleared: tuple[str, ...] = ()
        self._visibility: dict[QWidget, bool] = {}
        self._keep_enabled: dict[QCheckBox, bool] = {}
        for name, (label, _keep) in fields.items():
            row = label.parentWidget()
            layout = None if row is None else row.layout()
            if not isinstance(layout, QGridLayout):
                raise ValueError(f"The {name} editor requires a comparison row.")
            entry = QLineEdit()
            entry.setObjectName(f"reviewEdit{''.join(part.title() for part in name.split('_'))}")
            entry.setAccessibleName(f"Your {label.accessibleName().removeprefix('Proposed ')}")
            entry.setMaxLength(1024 if name == "genre" else 4096)
            entry.textChanged.connect(partial(self._entry_changed, entry))
            entry.hide()
            # In the proposed value's own cell (0.8.58: Keep moved left of Now).
            cell = cast(tuple[int, int, int, int], layout.getItemPosition(layout.indexOf(label)))
            layout.addWidget(entry, cell[0], cell[1])
            self._entries[name] = entry

        tag_pickers(self._entries)
        self.note_row = QWidget()
        note_layout = QHBoxLayout(self.note_row)
        note_layout.setContentsMargins(0, 0, 0, 0)
        label = QLabel("Evidence note")
        note_layout.addWidget(label)
        self.note = QLineEdit()
        self.note.setObjectName("reviewEditEvidenceNote")
        self.note.setAccessibleName("Evidence note explaining the edited values")
        self.note.setPlaceholderText("What confirms these values?")
        self.note.setMaxLength(500)
        self.note.textChanged.connect(lambda _text: self.changed.emit())
        label.setBuddy(self.note)
        note_layout.addWidget(self.note, 1)
        self.cancel_button = QPushButton("Cancel edits")
        self.cancel_button.setObjectName("reviewCancelEditsButton")
        self.cancel_button.clicked.connect(self.canceled)
        note_layout.addWidget(self.cancel_button)
        self.note_row.hide()

    def _entry_changed(self, entry: QLineEdit, text: str) -> None:
        entry.setAccessibleDescription("" if text.strip() else entry.placeholderText())
        self.changed.emit()

    def begin(
        self,
        target: ReviewDecisionTarget,
        values: Mapping[str, str | None],
        *,
        positions_editable: bool,
        cleared_fields: tuple[str, ...] = (),
        hide: tuple[QWidget, ...] = (),
    ) -> None:
        self.target = target
        self._original = {name: values.get(name) or "" for name in self._entries}
        self._cleared = tuple(
            name for name in cleared_fields if not self._fields[name][1].isChecked()
        )
        self._visibility = {widget: not widget.isHidden() for widget in hide}
        # Some fields were already locked by a policy before the editor took over.
        self._keep_enabled = {keep: keep.isEnabled() for _, keep in self._fields.values()}
        for widget in hide:
            widget.hide()
        for name, (label, keep) in self._fields.items():
            self._visibility[label] = not label.isHidden()
            label.hide()
            entry = self._entries[name]
            can_clear = name in CLEARABLE_FIELDS and bool(self._original[name])
            entry.setPlaceholderText(removed() if name in self._cleared or can_clear else "")
            entry.setAccessibleDescription(removed() if name in self._cleared else "")
            entry.setText(self._original[name])
            entry.setEnabled(
                not keep.isChecked() and (positions_editable or name not in {"track", "disc"})
            )
            keep.setEnabled(False)
            entry.show()
        self.note.clear()
        self.note_row.show()
        editors = [
            *(entry for entry in self._entries.values() if entry.isEnabled()),
            self.note,
        ]
        tab_order: list[QWidget] = [*editors, self.cancel_button]
        for current, following in pairwise(tab_order):
            QWidget.setTabOrder(current, following)
        focus = editors[0]
        focus.setFocus(Qt.FocusReason.OtherFocusReason)
        focus.selectAll()
        self.changed.emit()

    def close(self) -> None:
        if self.target is None:
            return
        self.target = None
        self.note_row.hide()
        for entry in self._entries.values():
            entry.hide()
        for widget, visible in self._visibility.items():
            widget.setVisible(visible)
        self._visibility.clear()
        for keep, enabled in self._keep_enabled.items():
            keep.setEnabled(enabled)
        self._keep_enabled.clear()

    def draft(self) -> tuple[ReviewDecisionTarget, tuple[str, ...], str] | None:
        """Include unfinished text too, before validation or normalization."""
        if self.target is None:
            return None
        return (
            self.target,
            tuple(entry.text() for entry in self._entries.values()),
            self.note.text(),
        )

    def ready(self) -> bool:
        return bool(
            self.target is not None
            and self.note.text().strip()
            and all(
                not entry.isEnabled()
                or not self._original[name]
                or entry.text().strip()
                or name in CLEARABLE_FIELDS
                for name, entry in self._entries.items()
            )
            and any(
                entry.isEnabled() and entry.text().strip() != self._original[name]
                for name, entry in self._entries.items()
            )
        )

    def values(self) -> InlineApprovalValues:
        text: dict[str, str] = {}
        numbers: dict[str, int] = {}
        clear: list[str] = []
        for name, entry in self._entries.items():
            if not entry.isEnabled():
                # A position editor disabled by settings is not an explicit Keep.
                if name in self._cleared:
                    clear.append(name)
                continue
            value = entry.text().strip()
            if not value:
                if not self._original[name] and name not in self._cleared:
                    continue
                if name not in CLEARABLE_FIELDS:
                    raise ValueError(f"{entry.accessibleName().capitalize()} needs a value.")
                clear.append(name)
            elif name in {"track", "disc"}:
                match = _POSITION.fullmatch(value)
                if match is None:
                    raise ValueError(f"Enter {name} as a number or as 1 of 12.")
                numbers[f"{name}_number"] = int(match[1])
                if match[2] is not None:
                    numbers[f"{name}_total"] = int(match[2])
            else:
                text[name] = value
        return InlineApprovalValues(self.note.text().strip(), text, numbers, tuple(clear))
