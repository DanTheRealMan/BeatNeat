"""Review earlier commands in Setup and Settings without opening personal scripts."""

from __future__ import annotations

from collections.abc import Callable, Mapping

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.installer.ai_apps import APP, AiApps, Change, CommandRenewal
from beatneat.ui.service_task import TaskRunner


def _text(words: str) -> QLabel:
    label = QLabel(words)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(
        Qt.TextInteractionFlag.TextSelectableByKeyboard
        | Qt.TextInteractionFlag.TextSelectableByMouse
    )
    return label


class EarlierCommands(QDialog):
    """Each confirmed change is independent of the installation and its later choices."""

    renewed = Signal(str)

    def __init__(
        self,
        apps: Callable[[], AiApps],
        earlier: Mapping[str, CommandRenewal | None],
        parent: QWidget,
    ) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Review earlier commands")
        self._apps = apps
        self._earlier = dict(earlier)
        self._preview: CommandRenewal | None = None
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._done)
        self._runner.failed.connect(self._failed)
        layout = QVBoxLayout(self)
        layout.addWidget(_text("Choose an AI app that still uses an earlier command."))
        self._choice = QComboBox()
        self._choice.setAccessibleName("Connected AI app")
        self._choice.setMinimumHeight(28)
        for key in self._earlier:
            self._choice.addItem(APP[key].name, key)
        layout.addWidget(self._choice)
        self.notice = _text("No AI apps are connected.")
        layout.addWidget(self.notice)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        self.change = QPushButton("Change command now")
        self.change.setAutoDefault(False)
        self.change.setEnabled(False)
        self.change.clicked.connect(self._confirm)
        buttons.addButton(self.change, QDialogButtonBox.ButtonRole.ActionRole)
        for button in buttons.buttons():
            button.setMinimumHeight(28)
        layout.addWidget(buttons)
        self.resize(530, self.sizeHint().height())
        self._choice.currentIndexChanged.connect(self._review)
        self._review()

    def _review(self) -> None:
        self._preview = self._earlier.get(self._choice.currentData())
        self.change.setEnabled(self._preview is not None)
        if self._preview is not None:
            self.notice.setText(
                f"{self._preview.summary} First check that the new command works. This changes "
                "the AI app now, even if you cancel setup. It keeps the connection name, "
                "options and permissions. Playback connections stay as they are."
            )
        else:
            self.notice.setText(
                "Update this command by hand in the app's server settings. "
                "Keep its existing options and permissions."
            )

    def _confirm(self) -> None:
        preview = self._preview
        if preview is None:
            return
        self._preview = None
        self._choice.setEnabled(False)
        self.change.setEnabled(False)
        self.notice.setText("Changing the command…")
        apps = self._apps
        self._runner.start(preview.key, lambda _: apps().renew_command(preview))

    def _done(self, key: str, result: object) -> None:
        self._choice.setEnabled(True)
        if not isinstance(result, Change):
            self._failed(key, "")
            return
        if result.ok:
            self._earlier.pop(key, None)
            self.renewed.emit(key)
            self._choice.removeItem(self._choice.findData(key))
            self._choice.setCurrentIndex(-1)
            self._choice.setPlaceholderText("Choose another AI app")
            self._choice.setVisible(bool(self._earlier))
            self.change.setVisible(bool(self._earlier))
            if self._earlier:
                self._choice.setFocus()
        self.notice.setText(result.message)

    def _failed(self, phase: str, message: str) -> None:
        self._choice.setEnabled(True)
        self.notice.setText("Could not check the command. Review the app's settings.")

    def reject(self) -> None:
        if self._runner.busy:
            return
        self._runner.close()
        super().reject()
