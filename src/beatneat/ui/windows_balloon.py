"""A silent Windows balloon with the same click action as the Qt notification.

QSystemTrayIcon.showMessage has no NIIF_NOSOUND option. Give the shell a short-lived
icon with our own callback window. Do not guess the handle or id of Qt's private icon.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes as w
from typing import Any

from PySide6.QtCore import QByteArray, QTimer
from PySide6.QtGui import QWindow
from PySide6.QtWidgets import QSystemTrayIcon

_NIM_ADD, _NIM_MODIFY, _NIM_DELETE = 0, 1, 2
_NIF_MESSAGE, _NIF_ICON, _NIF_TIP, _NIF_INFO = 1, 2, 4, 16
_NIIF_INFO, _NIIF_NOSOUND = 1, 16
_CALLBACK = 0x8000 + 42  # WM_APP + 42
_CLICK = 0x400 + 5  # NIN_BALLOONUSERCLICK
_LEFT_UP = 0x202


class _IconData(ctypes.Structure):
    # NOTIFYICONDATAW through dwInfoFlags (NOTIFYICONDATAW_V2_SIZE).
    _fields_ = [
        ("cbSize", w.DWORD),
        ("hWnd", w.HWND),
        ("uID", w.UINT),
        ("uFlags", w.UINT),
        ("uCallbackMessage", w.UINT),
        ("hIcon", w.HICON),
        ("szTip", w.WCHAR * 128),
        ("dwState", w.DWORD),
        ("dwStateMask", w.DWORD),
        ("szInfo", w.WCHAR * 256),
        ("uTimeout", w.UINT),
        ("szInfoTitle", w.WCHAR * 64),
        ("dwInfoFlags", w.DWORD),
    ]


def _clip(text: str, capacity: int) -> str:
    """Allow for a terminating NUL and non-BMP characters in a Windows WCHAR array."""
    return text.encode("utf-16-le", "replace")[: 2 * (capacity - 1)].decode("utf-16-le", "ignore")


def _data(hwnd: int, title: str, message: str) -> _IconData:
    return _IconData(
        cbSize=_IconData.dwInfoFlags.offset + ctypes.sizeof(w.DWORD),
        hWnd=hwnd,
        uID=1,
        uFlags=_NIF_MESSAGE | _NIF_ICON | _NIF_TIP | _NIF_INFO,
        uCallbackMessage=_CALLBACK,
        szTip="BeatNeat",
        szInfo=_clip(message, 256),
        uTimeout=10_000,
        szInfoTitle=_clip(title, 64),
        dwInfoFlags=_NIIF_INFO | _NIIF_NOSOUND,
    )


def _notify(command: int, data: _IconData) -> bool:
    notify = ctypes.WinDLL("shell32").Shell_NotifyIconW
    notify.argtypes = [w.DWORD, ctypes.POINTER(_IconData)]
    notify.restype = w.BOOL
    return bool(notify(command, ctypes.byref(data)))


class _Balloon(QWindow):
    def __init__(self, tray: QSystemTrayIcon) -> None:
        super().__init__()
        self._tray = tray
        self._registered = False
        self._timeout = QTimer(self)
        self._timeout.setSingleShot(True)
        self._timeout.timeout.connect(self.remove)
        tray.destroyed.connect(self.remove)

    def send(self, title: str, message: str, *, temporary: bool) -> None:
        data = _data(int(self.winId()), title, message)
        image: Any = self._tray.icon().pixmap(32, 32).toImage()  # toHICON: only in Windows stubs
        handle = image.toHICON()
        data.hIcon = handle
        try:
            # Explorer can restart between notices. Register again if the old icon is gone.
            self._registered = (self._registered and _notify(_NIM_MODIFY, data)) or _notify(
                _NIM_ADD, data
            )
        finally:
            if handle:
                ctypes.WinDLL("user32").DestroyIcon(w.HICON(handle))
        if temporary:
            self._timeout.start(30_000)

    def remove(self) -> None:
        self._timeout.stop()
        if self._registered:
            self._registered = False
            _notify(_NIM_DELETE, _data(int(self.winId()), "", ""))

    def nativeEvent(
        self, eventType: QByteArray | bytes | bytearray | memoryview, message: int
    ) -> object:
        if message and self._registered:
            native = w.MSG.from_address(int(message))
            if native.message == _CALLBACK and native.lParam in (_CLICK, _LEFT_UP):
                self.remove()
                self._tray.messageClicked.emit()
                return True, 0
        return super().nativeEvent(eventType, message)


def send_silently(tray: QSystemTrayIcon, title: str, message: str) -> None:
    balloon = getattr(tray, "_silent_balloon", None)
    if balloon is None:
        balloon = _Balloon(tray)
        tray._silent_balloon = balloon  # type: ignore[attr-defined]
    balloon.send(title, message, temporary=tray.isVisible())
