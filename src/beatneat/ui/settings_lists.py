"""Navigate by pin or profile difference without constructing the settings editors."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from beatneat.ui import messages_settings as words
from beatneat.ui.documentation_business_logic import SETTINGS_REFERENCE
from beatneat.ui.search_clear import enable_search_clear
from beatneat.ui.settings_captions import field_caption
from beatneat.ui.settings_layout import former_location, subgroup_path

if TYPE_CHECKING:
    from beatneat.ui.settings_workspace import SettingsWorkspace


class SettingsList(QDialog):
    """The profile card's two views share navigation and keyboard actions."""

    def __init__(self, workspace: SettingsWorkspace) -> None:
        super().__init__(workspace)
        self._workspace = workspace
        self._compare = False
        self._names = {
            item.field: field_caption(item.field, item.topic) for item in SETTINGS_REFERENCE
        }
        self._terms = {
            key: " ".join((name, subgroup_path(key), former_location(key))).casefold()
            for key, name in self._names.items()
        }
        layout = QVBoxLayout(self)
        self.tip = QLabel()
        self.tip.setWordWrap(True)
        layout.addWidget(self.tip)
        self.search = QLineEdit()
        self.search.setAccessibleName(words.SEARCH())
        self.search.setPlaceholderText(words.SEARCH())
        enable_search_clear(self.search)
        layout.addWidget(self.search)
        from beatneat.ui.table_fit import explain_cut_titles

        self.table = QTableWidget(0, 4)
        explain_cut_titles(self.table.horizontalHeader())
        self.table.setHorizontalHeaderLabels(
            [words.SETTING(), words.LIST_SAVED(), words.PROFILE(), words.PENDING()]
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setTabKeyNavigation(False)
        self.table.setWordWrap(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setMinimumSectionSize(24)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setMinimumSectionSize(96)
        for column in range(1, 4):
            self.table.setColumnWidth(column, 150)
        layout.addWidget(self.table)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        actions = QHBoxLayout()
        layout.addLayout(actions)

        def button(text: str, action: Callable[[], None]) -> QPushButton:
            control = QPushButton(text)
            control.setMinimumHeight(24)
            control.setAutoDefault(False)
            control.clicked.connect(action)
            actions.addWidget(control)
            return control

        self.open_button = button(words.LIST_OPEN(), self._open)
        self.pin_button = button(words.PIN(), self._pin)
        self.reset_button = button(words.RESET(), self._reset)
        actions.addStretch()
        button(words.LIST_CLOSE(), self.reject)
        self.table.itemSelectionChanged.connect(self._selection)
        self.table.itemActivated.connect(self._open)
        self.search.textChanged.connect(self.refresh)
        self.search.returnPressed.connect(self._open)
        self.resize(820, 460)

    def present(self, *, compare: bool) -> None:
        self._compare = compare
        title = words.DIFFERENCES() if compare else words.PINS()
        self.setWindowTitle(title)
        self.table.setAccessibleName(title)
        self.tip.setText(words.COMPARE_TIP() if compare else words.PIN_TIP())
        self.reset_button.setVisible(compare)
        for column in range(1, 4):
            self.table.setColumnHidden(column, not compare)
        self.search.clear()
        self.refresh()
        self.open()
        self.search.setFocus()

    def _field(self) -> str:
        item = self.table.item(self.table.currentRow(), 0)
        return str(item.data(Qt.ItemDataRole.UserRole)) if item is not None else ""

    def refresh(self) -> None:
        workspace = self._workspace
        previous = self._field()
        terms = self.search.text().casefold().split()
        if self._compare:
            keys = workspace.changed_from_profile
        else:
            keys = tuple(self._names) if terms else workspace.pinned_fields
        fields = [key for key in keys if all(term in self._terms[key] for term in terms)]
        pending = {change.field: change.after for change in workspace.pending_changes}
        self.table.setRowCount(0)
        self.table.setRowCount(len(fields))
        for row, field in enumerate(fields):
            name = QTableWidgetItem(self._names[field])
            name.setData(Qt.ItemDataRole.UserRole, field)
            name.setToolTip(subgroup_path(field))
            self.table.setItem(row, 0, name)
            if self._compare:
                saved, profile = workspace.comparison_values(field)
                for column, value in enumerate((saved, profile, pending.get(field, "")), 1):
                    item = QTableWidgetItem(value)
                    item.setToolTip(value)
                    self.table.setItem(row, column, item)
        if fields:
            self.table.setCurrentCell(fields.index(previous) if previous in fields else 0, 0)
        self.status.setText(words.NO_MATCHES() if not fields and terms else "")
        self._selection()

    def _selection(self) -> None:
        field = self._field()
        self.open_button.setEnabled(bool(field))
        writable = bool(field) and self._workspace.lists_writable
        self.pin_button.setEnabled(writable)
        self.pin_button.setText(
            words.UNPIN() if field in self._workspace.pinned_fields else words.PIN()
        )
        self.reset_button.setEnabled(writable and field in self._workspace.changed_from_profile)

    def _open(self) -> None:
        if field := self._field():
            self.accept()
            self._workspace.open_shortcut(field)

    def _pin(self) -> None:
        if not self._workspace.toggle_pin(self._field()):
            self.status.setText(words.PIN_ERROR())
            return
        self.refresh()

    def _reset(self) -> None:
        self._workspace.reset_difference(self._field())
