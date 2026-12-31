"""Review one account's local MusicBrainz copy and its permission separately."""

from __future__ import annotations

from typing import cast

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.local_mirror import Adapter, Binding, Mirror, Mode, Target, user_store
from beatneat.ui.notices import show_notice
from beatneat.ui.service_task import TaskRunner


class MirrorDialog(QDialog):
    def __init__(self, parent: QWidget | None, mirror: Mirror, *, url: str = "") -> None:
        super().__init__(parent)
        self.setWindowTitle("MusicBrainz on this computer")
        self.mirror = mirror
        self.runner = TaskRunner(self)
        self.runner.succeeded.connect(self._completed)
        self.runner.failed.connect(self._failed)
        self._pending: Target | None = None
        self.original = mirror.store.read()
        target = self.original.target
        layout = QVBoxLayout(self)
        note = QLabel(
            "BeatNeat status checks lookup and search on this computer. "
            "It does not change the MusicBrainz address used for research."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        self.form = QFormLayout()
        layout.addLayout(self.form)
        self.mode = QComboBox()
        self.mode.addItem("Address only", "address")
        self.mode.addItem("WSL service", "wsl")
        self.mode.addItem("Docker Compose", "compose")
        if target:
            self.mode.setCurrentIndex(self.mode.findData(target.mode))
        self.url = QLineEdit(target.url if target else url)
        self.url.setPlaceholderText("http://localhost:5000")
        self.name = QLineEdit(target.name if target else "")
        self.services = QLineEdit(", ".join(target.services) if target else "")
        self.file = QLineEdit(target.file if target else "")
        for title, field in (
            ("Local &address", self.url),
            ("&How it runs", self.mode),
            ("&Distribution or project", self.name),
            ("&Services", self.services),
            ("&Compose file", self.file),
        ):
            field.setMinimumHeight(28)
            field.setAccessibleName(title.replace("&", ""))
            self.form.addRow(title, field)
        self.allow = QCheckBox("Allow BeatNeat status to start and stop this copy")
        self.allow.setMinimumHeight(28)
        self.allow.setChecked(self.original.allowed)
        layout.addWidget(self.allow)
        self.hint = QLabel()
        self.hint.setTextFormat(Qt.TextFormat.PlainText)
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.forget = buttons.addButton("Forget permission", QDialogButtonBox.ButtonRole.ActionRole)
        self.forget.setVisible(self.original.allowed)
        self.forget.clicked.connect(self._forget)
        self.save = buttons.addButton("Save", QDialogButtonBox.ButtonRole.AcceptRole)
        self.save.clicked.connect(self._save)
        buttons.rejected.connect(self.reject)
        for button in buttons.buttons():
            button.setMinimumHeight(28)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setDefault(True)
        layout.addWidget(buttons)
        self.mode.currentIndexChanged.connect(self._show_fields)
        self._show_fields()
        self.runner.busy_changed.connect(self._busy)

    def _busy(self, busy: bool) -> None:
        for field in (
            self.mode,
            self.name,
            self.services,
            self.file,
            self.url,
            self.save,
            self.forget,
        ):
            field.setEnabled(not busy)
        self.allow.setEnabled(not busy and self.mode.currentData() != "address")

    def reject(self) -> None:
        if not self.runner.busy:
            super().reject()

    def _show_fields(self) -> None:
        mode = self.mode.currentData()
        self.form.setRowVisible(self.file, mode == "compose")
        for field in (self.name, self.services):
            self.form.setRowVisible(field, mode != "address")
        if mode == "address":
            self.allow.setChecked(False)
        self.allow.setEnabled(mode != "address")
        if mode == "wsl":
            hint = "Enter the distribution and one service ending in .service."
        elif mode == "compose":
            hint = (
                "Enter a local project, its existing services in start order, "
                "separated by commas, and the full path to its Compose file."
            )
        else:
            hint = "Leave the local address empty to stop watching this copy."
        self.hint.setText(hint)

    def _save(self) -> None:
        mode = cast(Mode, self.mode.currentData())
        address = self.url.text().strip().rstrip("/")
        if not address and mode == "address":
            self._store(None, None)
            return
        try:
            target = Target(
                address,
                mode,
                self.name.text().strip() if mode != "address" else "",
                tuple(x.strip() for x in self.services.text().split(","))
                if mode != "address"
                else (),
                self.file.text().strip() if mode == "compose" else "",
            )
        except ValueError as exc:
            self.hint.setText(str(exc))
            return
        self._pending = target
        if self.allow.isChecked():
            self.hint.setText("Checking the local service identity…")
            self.runner.start("identify", lambda _: self.mirror.adapter.identify(target))
        else:
            self._store(target, None)

    def _completed(self, _phase: str, result: object) -> None:
        target = self._pending
        if isinstance(result, Binding) and target and self.confirm(target, result):
            self._store(target, result)
        else:
            self.hint.setText("Permission is unchanged.")

    def confirm(self, target: Target, binding: Binding) -> bool:
        text = [target.url, target.name, ", ".join(target.services)]
        if target.file:
            text.append(target.file)
            text.extend(binding.containers)
        dialog = show_notice("box", self)
        dialog.setWindowTitle("Allow control of this MusicBrainz copy?")
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(
            "Allow BeatNeat status to start this copy before the server "
            "and stop it after the server exits?"
        )
        dialog.setInformativeText(
            "Only this account and this copy. Choose Forget permission here to withdraw access.\n\n"
            + "\n".join(text)
        )
        allow = dialog.addButton("Allow control", QMessageBox.ButtonRole.AcceptRole)
        cancel = dialog.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(cancel)
        dialog.setEscapeButton(cancel)
        dialog.exec()
        approved = dialog.clickedButton() is allow
        dialog.deleteLater()
        return approved

    def _store(self, target: Target | None, binding: Binding | None) -> None:
        try:
            if self.mirror.store.read() != self.original:
                self.hint.setText("Settings changed. Reopen this window to review them.")
                return
            if target is None:
                self.mirror.store.clear()
            else:
                self.mirror.store.save(target, binding)
        except (OSError, ValueError):
            self._failed("save", "")
            return
        self.accept()

    def _forget(self) -> None:
        if self.original.target:
            self._store(self.original.target, None)

    def _failed(self, _phase: str, _message: str) -> None:
        self.hint.setText("Could not verify this copy. Check the local address and service names.")


def configure(parent: QWidget | None, mirror: Mirror | None = None, *, url: str = "") -> bool:
    try:
        dialog = MirrorDialog(parent, mirror or Mirror(user_store(), Adapter()), url=url)
    except (OSError, ValueError):
        show_notice("warning", parent, "MusicBrainz", "Check the local status settings folder.")
        return False
    accepted = bool(dialog.exec())
    dialog.deleteLater()
    return accepted
