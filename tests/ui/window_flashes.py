"""Record the widgets shown as windows of their own while a UI test runs (0.8.61).

A widget made without a parent and shown (``show()``, ``setVisible(True)``) before a layout or a
parent takes it is a window of its own until it is placed. On Windows each one flashes on the
screen for a moment. Activity's rows did it in 0.8.11. In 0.8.60 Settings' sub-group lines did it,
one window per sub-group each time a group was first opened from Help's guide.

``recording_window_shows`` records every such show while the block runs. Dialogs, menus,
pop-ups and tooltips are meant to be windows and are not recorded, and neither are the windows
passed in (the main window).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QApplication, QDialog, QWidget

# The window types that are windows by design (a dialog, a menu or pop-up list, a tooltip...).
_INTENDED_TYPES = (
    Qt.WindowType.Dialog,
    Qt.WindowType.Sheet,
    Qt.WindowType.Drawer,
    Qt.WindowType.Popup,
    Qt.WindowType.Tool,
    Qt.WindowType.ToolTip,
    Qt.WindowType.SplashScreen,
)


class WindowShows(QObject):
    """Every widget shown as a window of its own (``shown``: its class and object name)."""

    def __init__(self, *allowed: QWidget) -> None:
        super().__init__()
        self._allowed = allowed
        self.shown: list[str] = []

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            event.type() == QEvent.Type.Show
            and isinstance(watched, QWidget)
            and watched.isWindow()
            and not any(watched is window for window in self._allowed)
            and not isinstance(watched, QDialog)
            and watched.windowType() not in _INTENDED_TYPES
        ):
            self.shown.append(f"{type(watched).__name__} {watched.objectName()}".strip())
        return False


@contextmanager
def recording_window_shows(*allowed: QWidget) -> Iterator[WindowShows]:
    """Record the widgets shown as windows of their own while the block runs (``allowed``: the
    windows meant to show, such as the main window)."""

    application = QApplication.instance()
    assert isinstance(application, QApplication)
    recorder = WindowShows(*allowed)
    application.installEventFilter(recorder)
    try:
        yield recorder
    finally:
        application.removeEventFilter(recorder)


__all__ = ["WindowShows", "recording_window_shows"]
