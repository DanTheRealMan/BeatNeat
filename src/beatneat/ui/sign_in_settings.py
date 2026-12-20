"""A reviewed, per-user setup action. It never changes the current server."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from beatneat.installer.native_status import Choice
from beatneat.installer.sign_in_settings import Selection
from beatneat.ui import review_messages as words


class SignInDialog(QDialog):
    def __init__(self, parent: QWidget | None, previous: Selection) -> None:
        super().__init__(parent)
        self.setWindowTitle("BeatNeat at sign-in")
        layout = QVBoxLayout(self)
        old = previous.choice
        self.use = QCheckBox(words.INSTALLER_SERVER_USE())
        self.use.setChecked(old.use)
        server_detail = words.INSTALLER_SERVER_DETAIL()
        self.use.setAccessibleDescription(server_detail)
        self.use.setEnabled(not previous.common)
        layout.addWidget(self.use)
        layout.addWidget(QLabel(server_detail))
        self.icon = QCheckBox(words.INSTALLER_SHOW_ICON())
        self.icon.setChecked(old.icon or not old.use)
        self.server = QCheckBox(words.INSTALLER_START_SERVER())
        self.server.setChecked(old.server)
        self.server.setEnabled(not previous.common)
        for box in (self.use, self.icon, self.server):
            box.setMinimumHeight(28)
        advanced = QWidget()
        choices = QFormLayout(advanced)
        choices.addRow(self.icon)
        choices.addRow(self.server)
        self.port = QSpinBox()
        self.port.setRange(1024, 65535)
        self.port.setValue(old.port)
        self.port.setEnabled(not previous.common)
        self.port.setAccessibleName("Local server port")
        self.port.setMinimumHeight(28)
        choices.addRow("Local server &port", self.port)
        if previous.common:
            note = QLabel(
                "The server starts for everyone on this computer. "
                "An administrator can change that in Windows setup."
            )
            note.setWordWrap(True)
            choices.addRow(note)
        if previous.native and previous.native.deleted:
            note = QLabel("The saved start is missing. Saving these choices adds it again.")
            note.setWordWrap(True)
            choices.addRow(note)
        layout.addWidget(advanced)
        self.use.toggled.connect(advanced.setVisible)
        advanced.setVisible(old.use)
        layout.addWidget(QLabel("These choices take effect the next time you sign in."))
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        for button in buttons.buttons():
            button.setMinimumHeight(28)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setDefault(True)
        layout.addWidget(buttons)

    def choice(self) -> Choice:
        use = self.use.isChecked()
        return Choice(
            use, use and self.icon.isChecked(), use and self.server.isChecked(), self.port.value()
        )
