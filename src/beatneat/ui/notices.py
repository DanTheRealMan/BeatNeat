"""Single point for Qt notice presentation and the desktop's opt-in alert events.

Qt's native message boxes and Windows tray balloons can make their own sounds.
Keep all presentation silent. Only an identified job may ask for an alert.
"""

from __future__ import annotations

import logging
import sys
import time
from typing import Any, Literal, cast, overload

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import QAbstractButton, QApplication, QMessageBox, QSystemTrayIcon

from beatneat.ui.closing import ClosingBox, window_closing

_Kind = Literal["question", "information", "warning", "critical"]
_ICONS = {
    "question": QMessageBox.Icon.Question,
    "information": QMessageBox.Icon.Information,
    "warning": QMessageBox.Icon.Warning,
    "critical": QMessageBox.Icon.Critical,
}
_QT_METHODS = {kind: getattr(QMessageBox, kind) for kind in _ICONS}
_LOG = logging.getLogger(__name__)


@overload
def show_notice(kind: Literal["box"], *args: Any, **kwargs: Any) -> QMessageBox: ...


@overload
def show_notice(kind: Literal["tray"], *args: Any, **kwargs: Any) -> None: ...


@overload
def show_notice(kind: _Kind, *args: Any, **kwargs: Any) -> QMessageBox.StandardButton: ...


def show_notice(
    kind: _Kind | Literal["box", "tray"], *args: Any, **kwargs: Any
) -> QMessageBox | QMessageBox.StandardButton | None:
    """Keep custom buttons, modality and asynchronous opening under the caller's control.

    'box' prepares a quiet box for further configuration. The other requests display it
    immediately. Never infer urgency from a warning icon, title or text.
    """
    if kind == "tray":
        tray, title, message = args
        _record("notice", tray, "tray", "visual only")
        if (
            sys.platform == "win32"
            and QApplication.platformName() == "windows"
            and isinstance(tray, QSystemTrayIcon)
        ):
            from beatneat.ui.windows_balloon import send_silently

            send_silently(tray, title, message)
        else:
            if kwargs.get("completion"):
                tray.show()
            tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, 10_000)
        return None
    if kind == "box":
        custom = ClosingBox(*args, **kwargs)
        custom.setOption(QMessageBox.Option.DontUseNativeDialog)
        _record("custom", custom, "box", "visual only")
        return custom
    standard = QMessageBox.StandardButton
    # A closing window still says what it has to say. It asks nothing any more.
    if kind == "question" and window_closing(args[0]):
        return standard.NoButton
    # Keep the application's existing question/answer adapters (see write_dialog).
    method = getattr(QMessageBox, kind)
    if method is not _QT_METHODS[kind]:
        answer = cast(QMessageBox.StandardButton, method(*args, **kwargs))
        return standard.NoButton if kind == "question" and window_closing(args[0]) else answer
    parent, title, text, *buttons = args
    choices = standard.Yes | standard.No if kind == "question" else standard.Ok
    box = show_notice("box", _ICONS[kind], title, text, buttons[0] if buttons else choices, parent)
    if len(buttons) > 1:
        box.setDefaultButton(buttons[1])
    try:
        if kind == "question":
            box.exec()
            clicked: QAbstractButton | None = box.clickedButton()
        else:
            QMessageBox.exec(box)
            clicked = QMessageBox.clickedButton(box)
        return box.standardButton(clicked) if clicked is not None else standard.NoButton
    finally:
        box.deleteLater()


def dismiss_notice(tray: object) -> None:
    balloon = getattr(tray, "_silent_balloon", None)
    if balloon is not None:
        balloon.remove()


def _record(event: str, incident: object, channel: str, reason: str) -> None:
    if _LOG.isEnabledFor(logging.DEBUG):
        _LOG.debug(
            "notice time=%.3f event=%s incident=%x foreground=%s channel=%s reason=%s",
            time.monotonic(),
            event,
            id(incident),
            QApplication.applicationState() == Qt.ApplicationState.ApplicationActive,
            channel,
            reason,
        )


def job_notice(owner: QObject, thread: QObject | None, event: Literal["blocked", "failed"]) -> None:
    """Run on the GUI thread only, after stale or cancelled results have been discarded."""
    from beatneat.ui import desktop_notifications, thread_lifetime

    if thread is None:
        return
    started = thread_lifetime.started_at(thread)
    if event == "failed" and (
        started is None or time.monotonic() - started < desktop_notifications.LONG_JOB_SECONDS
    ):
        _record(event, thread, "desktop", "short or unknown duration")
        return
    if thread.property("beatneatNoticeSent"):
        _record(event, thread, "desktop", "already announced")
        return
    thread.setProperty("beatneatNoticeSent", True)
    current: QObject | None = owner
    while current is not None:
        settings = getattr(current, "_user_settings", None)
        if settings is not None:
            if getattr(settings, "notification_sounds", None) == "attention":
                _record(event, thread, "desktop", "play")
                QApplication.beep()
                return
            break
        current = current.parent()
    _record(event, thread, "desktop", "silent or settings unavailable")
