"""The desktop approval dialog for connecting an AcoustID account."""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from threading import Event
from typing import Any, Protocol

from PySide6.QtCore import Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.providers.acoustid import (
    ACOUSTID_USER_KEY_URL,
)
from beatneat.providers.acoustid_link import valid_approval_address
from beatneat.ui import messages_acoustid_link as msg
from beatneat.ui import review_messages as words
from beatneat.ui import thread_lifetime
from beatneat.ui.service_task import TaskRunner

CONNECT_ACTION = msg.ACOUSTID_LINK_CONNECT.text
CONNECT_NOTICE = words.HOME_CONNECT_NOTE.text
_LINK_ERROR = msg.ACOUSTID_LINK_FAILED.text


def ask_acoustid_user_key(parent: QWidget, open_page: Callable[[], None]) -> tuple[str, bool]:
    """Keep the manual key page beside the masked entry, away from browser approval."""
    dialog = QDialog(parent)
    dialog.setWindowTitle(msg.ACOUSTID_LINK_MANUAL())
    layout = QVBoxLayout(dialog)
    link = QPushButton(msg.ACOUSTID_LINK_PAGE(), dialog)
    link.setObjectName("getAcoustidUserKeyButton")
    link.setAccessibleName(msg.ACOUSTID_LINK_WEB())
    link.setToolTip(msg.ACOUSTID_LINK_BROWSER(url=ACOUSTID_USER_KEY_URL))
    link.setMinimumHeight(24)
    link.setAutoDefault(False)
    link.clicked.connect(open_page)
    layout.addWidget(link, alignment=Qt.AlignmentFlag.AlignLeft)
    label = QLabel(msg.ACOUSTID_LINK_PASTE(), dialog)
    edit = QLineEdit(dialog)
    edit.setEchoMode(QLineEdit.EchoMode.Password)
    edit.setAccessibleName(msg.ACOUSTID_LINK_KEY())
    edit.setMinimumHeight(24)
    label.setBuddy(edit)
    layout.addWidget(label)
    layout.addWidget(edit)
    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel, dialog
    )
    buttons.button(QDialogButtonBox.StandardButton.Save).setText(msg.ACOUSTID_LINK_SAVE())
    buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(msg.ACOUSTID_LINK_CANCEL())
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    edit.setFocus()
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return "", False
        return edit.text(), True
    finally:
        edit.setText("")
        dialog.deleteLater()


class AcoustIdLinkService(Protocol):
    """One in-memory link session whose results never contain a user key.

    Pending results carry the validated AcoustID approval URL. Terminal results carry a
    user-facing message prepared by the service.
    """

    def start_acoustid_link(
        self, *, is_cancelled: Callable[[], bool] | None = None
    ) -> dict[str, Any]: ...

    def poll_acoustid_link(self, link_id: str) -> dict[str, Any]: ...

    def close_acoustid_link(self) -> None: ...


class AcoustIdLinkDialog(QDialog):
    approved = Signal()

    def __init__(self, parent: QWidget, service: AcoustIdLinkService) -> None:
        super().__init__(parent)
        self.setObjectName("acoustidAccountLinkDialog")
        self.setWindowTitle(msg.ACOUSTID_LINK_TITLE())
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._service = service
        self._cancelled = Event()
        self._link_id = ""
        self._url = QUrl()
        self._deadline = 0.0

        body = QVBoxLayout(self)
        self._status = self._label("acoustidAccountLinkStatus")
        body.addWidget(self._status)
        self._code = self._label("acoustidAccountLinkCode")
        self._code.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByKeyboard)
        self._copy = self._button(
            msg.ACOUSTID_LINK_COPY(), "copyAcoustidLinkCodeButton", self._copy_code
        )
        code_row = QHBoxLayout()
        code_row.addWidget(self._code)
        code_row.addWidget(self._copy)
        code_row.addStretch()
        body.addLayout(code_row)

        self._address = self._label("acoustidAccountLinkUrl")
        self._address.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByKeyboard
            | Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self._open_page = self._button(
            msg.ACOUSTID_LINK_APPROVE(), "openAcoustidLinkPageButton", self._open_approval_page
        )
        self._countdown = self._label("acoustidAccountLinkTime")
        body.addWidget(self._address)
        body.addWidget(self._open_page, alignment=Qt.AlignmentFlag.AlignLeft)
        body.addWidget(self._countdown)

        actions = QHBoxLayout()
        self._retry = self._button(msg.ACOUSTID_LINK_NEW(), "retryAcoustidLinkButton", self.begin)
        self._cancel = self._button(
            msg.ACOUSTID_LINK_CANCEL(), "cancelAcoustidLinkButton", self.reject
        )
        actions.addStretch()
        actions.addWidget(self._retry)
        actions.addWidget(self._cancel)
        body.addLayout(actions)
        self._cancel.setFocus()

        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._result)
        self._runner.failed.connect(self._worker_failed)
        self._poll_timer = QTimer(self)
        self._poll_timer.setSingleShot(True)
        self._poll_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._poll_timer.timeout.connect(self._poll)
        self._countdown_timer = QTimer(self)
        self._countdown_timer.setInterval(250)
        self._countdown_timer.timeout.connect(self._update_countdown)
        self._destruction_guard = thread_lifetime.DestructionGuard(self, self._stop)
        self._clear_code()
        self._retry.hide()

    def _label(self, name: str) -> QLabel:
        label = QLabel(self)
        label.setObjectName(name)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        return label

    def _button(self, text: str, name: str, action: Callable[[], None]) -> QPushButton:
        button = QPushButton(text, self)
        button.setObjectName(name)
        button.setMinimumHeight(24)
        button.setAutoDefault(False)
        button.clicked.connect(action)
        return button

    @Slot()
    def begin(self) -> None:
        if self._runner.busy or self._cancelled.is_set():
            return
        self._clear_code()
        self._retry.hide()
        self._cancel.setText(msg.ACOUSTID_LINK_CANCEL())
        self._cancel.setFocus()
        self._status.setText(msg.ACOUSTID_LINK_REQUEST())
        service, cancelled = self._service, self._cancelled
        self._runner.start(
            "start", lambda _progress: service.start_acoustid_link(is_cancelled=cancelled.is_set)
        )

    @Slot()
    def _poll(self) -> None:
        service, link_id = self._service, self._link_id
        if link_id and not self._cancelled.is_set():
            self._runner.start("poll", lambda _progress: service.poll_acoustid_link(link_id))

    @Slot(str, object)
    def _result(self, phase: str, result: object) -> None:
        if self._cancelled.is_set():
            return
        if not isinstance(result, dict):
            self._show_failure(msg.ACOUSTID_LINK_FAILED())
            return
        status = result.get("status")
        if phase == "poll" and result.get("link_id") != self._link_id:
            # A refusal can be returned before a session is found. An earlier
            # session's result, especially an approval, must never change this one.
            if "link_id" in result:
                return
            if status not in ("failed", "unknown"):
                self._show_failure(msg.ACOUSTID_LINK_FAILED())
                return
        if status == "pending":
            self._show_pending(result, opening=phase == "start")
            return
        message = result.get("message")
        if status == "approved":
            self._clear_code()
            self._status.setText(
                message if isinstance(message, str) else msg.ACOUSTID_LINK_CONNECTED()
            )
            self._cancel.setText(msg.ACOUSTID_LINK_CLOSE())
            self.approved.emit()
            return
        if status in ("declined", "expired", "revoked", "unknown", "cancelled", "failed"):
            self._show_failure(
                message if isinstance(message, str) else msg.ACOUSTID_LINK_FAILED(), status=status
            )
        else:
            self._show_failure(msg.ACOUSTID_LINK_FAILED())

    def _show_pending(self, result: dict[str, Any], *, opening: bool) -> None:
        link_id, code, address = (result.get(key) for key in ("link_id", "code", "url"))
        seconds_left, poll_after = (result.get(key) for key in ("seconds_left", "poll_after"))
        if (
            not isinstance(link_id, str)
            or not link_id
            or not isinstance(code, str)
            or not isinstance(address, str)
            or not valid_approval_address(code, address)
            or not isinstance(seconds_left, int)
            or not isinstance(poll_after, (int, float))
            or not math.isfinite(poll_after)
            or not 0 <= poll_after < 2_147_483
        ):
            self._show_failure(msg.ACOUSTID_LINK_FAILED())
            return
        url = QUrl(address)
        self._link_id = link_id
        self._url = url
        deadline = time.monotonic() + seconds_left
        self._deadline = deadline if opening else min(self._deadline, deadline)
        if opening:
            self._status.setText(msg.ACOUSTID_LINK_SIGN_IN())
            self._code.setText(code)
            self._code.setAccessibleName(msg.ACOUSTID_LINK_CODE(code=code))
            self._address.setText(address)
            for widget in (self._code, self._copy, self._address, self._open_page, self._countdown):
                widget.show()
            self._countdown_timer.start()
        elif isinstance(message := result.get("message"), str):
            self._status.setText(message)
        self._update_countdown()
        self._poll_timer.start(max(1, math.ceil(poll_after * 1000)))
        if opening:
            self._open_approval_page()

    @Slot()
    def _update_countdown(self) -> None:
        seconds = max(0, math.ceil(self._deadline - time.monotonic()))
        minutes, remainder = divmod(seconds, 60)
        self._countdown.setText(msg.ACOUSTID_LINK_EXPIRES(time=f"{minutes}:{remainder:02d}"))
        self._copy.setEnabled(seconds > 0)
        self._open_page.setEnabled(seconds > 0)

    @Slot()
    def _copy_code(self) -> None:
        if self._link_id and time.monotonic() < self._deadline:
            QGuiApplication.clipboard().setText(self._code.text())

    @Slot()
    def _open_approval_page(self) -> None:
        if (
            self._link_id
            and time.monotonic() < self._deadline
            and not QDesktopServices.openUrl(self._url)
        ):
            self._status.setText(msg.ACOUSTID_LINK_OPEN())

    @Slot(str, str)
    def _worker_failed(self, _phase: str, _message: str) -> None:
        if not self._cancelled.is_set():
            self._show_failure(msg.ACOUSTID_LINK_FAILED())

    def _show_failure(self, message: str, *, status: str = "failed") -> None:
        self._clear_code()
        self._status.setText(message)
        self._retry.setText(
            msg.ACOUSTID_LINK_NEW() if status == "expired" else msg.ACOUSTID_LINK_RETRY()
        )
        self._retry.show()
        self._cancel.setText(msg.ACOUSTID_LINK_CLOSE())

    def _clear_code(self) -> None:
        self._poll_timer.stop()
        self._countdown_timer.stop()
        self._link_id = ""
        self._url = QUrl()
        self._code.clear()
        self._code.setAccessibleName("")
        self._address.clear()
        self._countdown.clear()
        for widget in (self._code, self._copy, self._address, self._open_page, self._countdown):
            widget.hide()

    def _stop(self) -> None:
        if self._cancelled.is_set():
            return
        self._cancelled.set()
        self._clear_code()
        self._runner.discard()
        self._service.close_acoustid_link()
        thread_lifetime.release_threads_before_destruction(
            self, workers=(self._runner.worker,), wait_ms=0
        )

    def done(self, result: int) -> None:
        self._stop()
        super().done(result)
