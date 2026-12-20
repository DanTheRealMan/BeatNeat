"""Windows notifications for long jobs that finish in the background (0.8.4 part B).

When a job that ran at least ``LONG_JOB_SECONDS`` finishes while the window is not the active
one, the completion message is also sent as a Windows notification
(``QSystemTrayIcon.showMessage``) with the same title and detail. Clicking it brings the window
forward and opens the same place the message's View opens.

The setting ``windows_notifications`` (Settings > Appearance & diagnostics) turns them off. The
notification icon is shown only while a notification is waiting and is removed when the window
is active again, so BeatNeat keeps no permanent notification-area icon. Nothing here reads or
writes files; no notification is sent for an error (errors stay in the window).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Final, Protocol

from PySide6.QtCore import QObject, Slot
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QSystemTrayIcon, QWidget

LONG_JOB_SECONDS: Final = 30.0
NOTIFICATION_SHOWN_MS: Final = 10_000
NOTIFICATIONS_ON: Final = "long_jobs"


class TrayIcon(Protocol):
    """What the notifier uses of ``QSystemTrayIcon`` (tests pass a fake)."""

    @property
    def messageClicked(self) -> object: ...

    def show(self) -> None: ...

    def hide(self) -> None: ...

    def isVisible(self) -> bool: ...

    def showMessage(
        self, title: str, message: str, icon: QSystemTrayIcon.MessageIcon, msecs: int
    ) -> None: ...


def should_notify(
    *,
    setting: str,
    window_active: bool,
    elapsed_seconds: float | None,
    tray_available: bool,
) -> bool:
    """The gate: the setting is on, the window is in the background and the job was long."""

    return (
        setting == NOTIFICATIONS_ON
        and not window_active
        and elapsed_seconds is not None
        and elapsed_seconds >= LONG_JOB_SECONDS
        and tray_available
    )


def _default_tray(parent: QObject) -> QSystemTrayIcon:
    icon_path = Path(__file__).resolve().parents[1] / "assets" / "beatneat-icon-small.svg"
    tray = QSystemTrayIcon(QIcon(str(icon_path)), parent)
    tray.setToolTip("BeatNeat")
    return tray


class CompletionNotifier(QObject):
    """Sends a long job's completion as a Windows notification while the window is away."""

    def __init__(
        self,
        window: QWidget,
        *,
        setting: Callable[[], str],
        tray_factory: Callable[[QObject], TrayIcon] | None = None,
        tray_available: Callable[[], bool] = QSystemTrayIcon.isSystemTrayAvailable,
        window_active: Callable[[], bool] | None = None,
    ) -> None:
        super().__init__(window)
        self._window = window
        self._setting = setting
        self._tray_factory: Callable[[QObject], TrayIcon] = tray_factory or _default_tray
        self._tray_available = tray_available
        self._window_active = window_active or window.isActiveWindow
        self._tray: TrayIcon | None = None
        self._pending_view: Callable[[], None] | None = None
        self.sent: list[tuple[str, str]] = []

    def notify(
        self,
        title: str,
        detail: str,
        *,
        elapsed_seconds: float | None,
        view: Callable[[], None] | None = None,
    ) -> bool:
        """Send the notification when the gate allows it; True when it was sent."""

        if not should_notify(
            setting=self._setting(),
            window_active=self._window_active(),
            elapsed_seconds=elapsed_seconds,
            tray_available=self._tray_available(),
        ):
            return False
        tray = self._ensure_tray()
        tray.show()
        tray.showMessage(
            title,
            detail or title,
            QSystemTrayIcon.MessageIcon.Information,
            NOTIFICATION_SHOWN_MS,
        )
        self._pending_view = view
        self.sent.append((title, detail))
        return True

    @property
    def tray(self) -> TrayIcon | None:
        return self._tray

    def _ensure_tray(self) -> TrayIcon:
        if self._tray is None:
            self._tray = self._tray_factory(self)
            clicked = getattr(self._tray, "messageClicked", None)
            connect = getattr(clicked, "connect", None)
            if callable(connect):
                connect(self.open_from_notification)
        return self._tray

    @Slot()
    def open_from_notification(self) -> None:
        """The notification was clicked: bring the window forward on the relevant place."""

        window = self._window
        if window.isMinimized():
            window.showNormal()
        window.show()
        window.raise_()
        window.activateWindow()
        view, self._pending_view = self._pending_view, None
        if view is not None:
            view()
        self.window_activated()

    def window_activated(self) -> None:
        """The window is in front again: no notification needs the notification-area icon."""

        if self._tray is not None and self._tray.isVisible():
            self._tray.hide()


__all__ = [
    "LONG_JOB_SECONDS",
    "NOTIFICATIONS_ON",
    "CompletionNotifier",
    "TrayIcon",
    "should_notify",
]
