"""Show the desktop's database backup control without invoking it."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QObject, Qt, Signal, Slot
from PySide6.QtWidgets import QApplication, QDialog, QWidget

from beatneat.desktop_pages import listening, receive
from beatneat.installation_guard import installation_changed

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow


def _bring_forward(widget: QWidget) -> None:
    if widget.isMinimized():
        widget.setWindowState(widget.windowState() & ~Qt.WindowState.WindowMinimized)
    widget.raise_()
    widget.activateWindow()


def _open_dialog() -> QWidget | None:
    modal = QApplication.activeModalWidget()
    if modal is not None:
        return modal
    active = QApplication.activeWindow()
    if isinstance(active, QDialog) and active.isVisible():
        return active
    # When the status panel takes focus, even an unfinished dialog can be inactive.
    return next(
        (
            widget
            for widget in QApplication.topLevelWidgets()
            if isinstance(widget, QDialog) and widget.isVisible()
        ),
        None,
    )


class _Navigation(QObject):
    requested = Signal()

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self.window = window
        self.active = True
        self.requested.connect(self._open, Qt.ConnectionType.QueuedConnection)

    @Slot()
    def _open(self) -> None:
        if not self.active or installation_changed() or not self.window.isVisible():
            return
        dialog = _open_dialog()
        if dialog is not None:
            # Keep the draft, focus and choice of how to dismiss it with the person.
            # Repeated requests install the same filter just once.
            dialog.installEventFilter(self)
            _bring_forward(dialog)
            return
        _bring_forward(self.window)
        self.window._open_documented_setting("appearance_diagnostics", "databaseBackupButton")

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Hide:
            watched.removeEventFilter(self)
            self.requested.emit()
        return False


@contextmanager
def watch_pages(window: MainWindow) -> Iterator[None]:
    if not listening():
        yield
        return
    navigation = _Navigation(window)
    try:
        with receive(navigation.requested.emit):
            yield
    finally:
        navigation.active = False
