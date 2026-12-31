"""Shared Settings presentation for secret-free credential status."""

from __future__ import annotations

from collections.abc import Callable
from threading import Event
from typing import Literal

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QAbstractButton, QBoxLayout, QLabel, QLineEdit, QPushButton, QWidget

from beatneat.config import UserSettings
from beatneat.domain.credential_test import CredentialProvider, CredentialTestResult
from beatneat.providers.credentials import (
    CredentialResolutionError,
    SecureCredentialResolver,
    keyring_target,
)
from beatneat.providers.media_server_http import (
    MediaServerKind,
    media_server_credential_reference,
    navidrome_password_reference,
)
from beatneat.providers.media_server_jriver import decode_jriver_credential
from beatneat.ui import review_messages as words
from beatneat.ui.action_icons import _theme_tokens
from beatneat.ui.motion import reduced_motion_active
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.widget_paint import widget_painter

CHANGE_CREDENTIAL = "Change…"
# 0.8.64 (owner, T1019b): Safe Mode offers no key storage. A key's buttons say why instead.
SAFE_MODE_KEY_REASON = "Safe Mode changes no settings; start normally to store or remove a key."
_KEY_CONTROL = "mp3CleanerKeyControl"
_KEYS_LOCKED = "mp3CleanerKeysLocked"


def mark_key_control(*buttons: QAbstractButton) -> None:
    """Mark buttons that store or remove a key (``lock_key_controls`` finds them)."""

    for button in buttons:
        button.setProperty(_KEY_CONTROL, True)


def lock_key_controls(root: QWidget, reason: str) -> None:
    """Turn off every key button under ``root`` for good, ``reason`` as its tooltip."""

    for button in root.findChildren(QAbstractButton):
        if button.property(_KEY_CONTROL):
            button.setProperty(_KEYS_LOCKED, True)
            button.setEnabled(False)
            button.setToolTip(reason)


def set_key_control_enabled(button: QAbstractButton, enabled: bool) -> None:
    """``setEnabled`` for a key button: one ``lock_key_controls`` turned off stays off."""

    button.setEnabled(enabled and not button.property(_KEYS_LOCKED))


type CredentialState = Literal["Set", "Not set", "Rejected", "Built in"]
type CredentialAvailability = dict[str, tuple[str, bool]]
type CredentialSnapshot = Callable[[], tuple[UserSettings, CredentialProvider]]

_DOT_COLOURS = {"Set": "ok", "Not set": "muted", "Rejected": "danger", "Built in": "ok"}
_STORAGE = "Uses the system credential store."


class CredentialStatusLabel(QLabel):
    """A status word and indicator whose text and tooltip contain no credential values."""

    test_availability_changed = Signal(bool)
    credential_changed = Signal()

    def __init__(self, object_name: str, label: str) -> None:
        super().__init__()
        self.setObjectName(object_name)
        self.setAccessibleName(f"{label} credential status")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setProperty("dotBefore", True)  # the style sheet leaves the dot its room
        self.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self.test_available = False
        self._test_message = ""
        self._detail = ""
        self._angle: int | None = None
        self._available = False
        self._built_in = False
        self._rejected = False
        self.show_state("Not set")

    def show_state(self, state: CredentialState, detail: str = "") -> None:
        self._state: CredentialState = (
            "Built in" if self._built_in and state != "Rejected" else state
        )
        self._render()
        self.show_detail(detail)

    def set_built_in(self, built_in: bool) -> None:
        if self._built_in != built_in:
            self._built_in = built_in
            self.set_available(built_in)

    def set_available(self, available: bool, detail: str = "", *, verified: bool = True) -> None:
        self._available = available
        test_available = available and verified
        if test_available != self.test_available:
            self.test_available = test_available
            self.test_availability_changed.emit(test_available)
        self.show_state("Rejected" if self._rejected else "Set" if available else "Not set", detail)

    def set_rejected(self, rejected: bool) -> None:
        if rejected != self._rejected:
            self._rejected = rejected
            self.show_state(
                "Rejected" if rejected else "Set" if self._available else "Not set",
                (
                    "Choose Use my own key… to replace the refused key."
                    if self._built_in
                    else "Choose Change… to replace the refused credential."
                )
                if rejected
                else "",
            )

    def show_detail(self, detail: str = "") -> None:
        self._detail = detail
        source = "Included with BeatNeat." if self._built_in else _STORAGE
        description = f"{source} {detail} {self._test_message}".strip()
        self.setToolTip(description)
        self.setAccessibleDescription(f"{self._state}. {description}")
        self.update()

    def show_test(self, message: str) -> None:
        self._test_message = message
        self._render()
        self.show_detail(self._detail)

    def _render(self) -> None:
        if self._test_message:
            self.setWordWrap(True)
            self.setText(f"{self._state} · {self._test_message}")
        else:
            self.setWordWrap(False)
            self.setText(self._state)

    def show_spinner(self, angle: int | None) -> None:
        self._angle = angle
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            colour = QColor(_theme_tokens()[_DOT_COLOURS[self._state]])
            if self._angle is None:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(colour)
                painter.drawEllipse(QPointF(4, self.height() / 2), 3.0, 3.0)
            else:
                painter.setPen(QPen(colour, 1.5))
                painter.drawArc(QRectF(1, self.height() / 2 - 3, 6, 6), self._angle * 16, 245 * 16)


class CredentialTestButton(QPushButton):
    """Run a secret-free Settings snapshot on a worker with a cooperative stop."""

    # Whether the server's own certificate has to be looked at first (Navidrome).
    tested = Signal(bool)

    def __init__(
        self,
        status: CredentialStatusLabel,
        label: str,
        snapshot: CredentialSnapshot,
        *,
        ready: Callable[[], bool] | None = None,
        check_connection: bool = False,
    ) -> None:
        action = "Check connection" if check_connection else "Test"
        super().__init__(action)
        self.setObjectName(f"{status.objectName()}TestButton")
        self.setMinimumHeight(24)
        self.setToolTip(
            "Check the player API key and scan permission for this address."
            if check_connection
            else (
                "Test the stored key with one request, when the feature that uses it may go online."
            )
        )
        self._action = action
        self._check_connection = check_connection
        self._status = status
        self._label = label
        self._snapshot = snapshot
        self._ready = ready
        self._runner: TaskRunner | None = None
        self._cancel: Event | None = None
        self._spinner: QTimer | None = None
        self._angle = 0
        self._refresh_button()
        self.clicked.connect(self._click)
        status.test_availability_changed.connect(self._availability_changed)
        status.credential_changed.connect(self.reset)

    def minimumSizeHint(self) -> QSize:
        """A narrow row never cuts the button's words off (0.8.67)."""

        return self.sizeHint().expandedTo(QSize(24, 24))

    @Slot(bool)
    def _availability_changed(self, _available: bool) -> None:
        self.reset()

    @Slot()
    def reset(self) -> None:
        self._cancel_current()
        self._status.show_test("")
        self._refresh_button()

    def _cancel_current(self) -> None:
        if self._cancel is not None:
            self._cancel.set()
        if self._runner is not None and self._runner.busy:
            self._runner.leave_read()
            self._cancel = None
        self._stop_spinner()

    def _refresh_button(self) -> None:
        busy = self._runner is not None and self._runner.busy
        stopping = self._cancel is not None and self._cancel.is_set()
        # 0.8.61 (job controls): a running test has Cancel, not Stop.
        self.setText("Cancel" if busy and not stopping else self._action)
        self.setAccessibleName(
            f"Cancel testing {self._label}"
            if busy and not stopping
            else f"Check {self._label} connection"
            if self._check_connection
            else f"Test {self._label} credential"
        )
        self.setEnabled(
            (busy and not stopping)
            or (
                not busy
                and (self._check_connection or self._status.test_available)
                and (self._ready is None or self._ready())
            )
        )

    @Slot()
    def _click(self) -> None:
        if self._runner is not None and self._runner.busy:
            self._cancel_current()
            self._status.show_test(
                "Connection check cancelled." if self._check_connection else "Test cancelled."
            )
            self._refresh_button()
            return
        try:
            settings, provider = self._snapshot()
        except ValueError as error:
            # Snapshot validators only raise fixed UI messages, never an address or reference.
            self._status.show_test(str(error))
            return
        if self._runner is None:
            self._runner = TaskRunner(self.window())
            self._runner.succeeded.connect(self._finished)
            self._runner.failed.connect(self._failed)
            self._runner.busy_changed.connect(self._busy_changed)
            self._runner.show_elapsed(self._waiting)
        cancel = Event()
        self._cancel = cancel

        def verify(_progress: object) -> CredentialTestResult:
            from beatneat.application.credential_test import test_stored_credential

            return test_stored_credential(settings, provider, is_cancelled=cancel.is_set)

        self._status.show_test("Checking connection…" if self._check_connection else "Testing…")
        self._runner.start("credential_test", verify)

    def _waiting(self, seconds: int) -> None:
        testing = "Checking connection…" if self._check_connection else "Testing…"
        self._status.show_test(f"{testing} · {words.WORK_ELAPSED(n=seconds)}")

    @Slot(bool)
    def _busy_changed(self, busy: bool) -> None:
        if busy:
            self._start_spinner()
        else:
            self._cancel = None
            self._stop_spinner()
        self._refresh_button()

    @Slot(str, object)
    def _finished(self, _phase: str, result: object) -> None:
        if isinstance(result, CredentialTestResult):
            self._status.show_test(result.message)
            self.tested.emit(result.certificate_problem)

    @Slot(str, str)
    def _failed(self, _phase: str, _error: str) -> None:
        self._status.show_test(
            "Could not check the connection."
            if self._check_connection
            else "Could not complete the credential test."
        )

    def _start_spinner(self) -> None:
        if reduced_motion_active():
            return
        if self._spinner is None:
            self._spinner = QTimer(self)
            self._spinner.setInterval(125)
            self._spinner.timeout.connect(self._advance_spinner)
        self._spinner.start()

    @Slot()
    def _advance_spinner(self) -> None:
        if reduced_motion_active():
            self._stop_spinner()
            return
        self._angle = (self._angle + 45) % 360
        self._status.show_spinner(self._angle)

    def _stop_spinner(self) -> None:
        if self._spinner is not None:
            self._spinner.stop()
        self._status.show_spinner(None)


def add_credential_status(
    row: QWidget,
    layout: QBoxLayout,
    reference: QLineEdit,
    *,
    label: str,
    object_name: str,
    change_button: str,
) -> CredentialStatusLabel:
    """Keep the reference binding for the settings draft and expose its status in the row."""

    reference.setParent(row)
    reference.setProperty("settingsCredentialChangeButton", change_button)
    reference.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    reference.hide()
    status = CredentialStatusLabel(object_name, label)
    layout.addWidget(status, 1)
    return status


def writable_reference(current: str, default: str) -> str:
    """Keep a saved keyring target, or use the standard target when replacing another source."""

    current = current.strip()
    return current if keyring_target(current) is not None else default


def read_credential_availability(settings: UserSettings) -> CredentialAvailability:
    """Check saved credential presence on the status worker and return no secret values."""

    from beatneat.providers.audd_prepaid import AUDD_PREPAID_KEY_REFERENCE

    references = {
        "audd": AUDD_PREPAID_KEY_REFERENCE,
        "acoustid": settings.acoustid_credential_ref,
        "discogs": settings.discogs_credential_ref,
        "plex": settings.plex_credential_ref,
        "fanarttv": settings.fanarttv_credential_ref,
        "theaudiodb": settings.theaudiodb_credential_ref,
        "lastfm": settings.lastfm_credential_ref,
        "brave": settings.brave_search_credential_ref,
        "github": settings.github_credential_ref,
    }
    media_addresses: tuple[tuple[MediaServerKind, str], ...] = (
        ("jellyfin", settings.media_server_jellyfin.url),
        ("emby", settings.media_server_emby.url),
        ("navidrome", settings.media_server_navidrome.url),
        ("lidarr", settings.media_server_lidarr.url),
        ("jriver", settings.media_server_jriver.url),
    )
    for server, address in media_addresses:
        if address:
            try:
                references[server] = media_server_credential_reference(server, address)
            except ValueError:
                continue
    # 0.8.63: each Kodi device's password (the Kodi row shows the chosen device's).
    for index, device in enumerate(settings.media_server_kodi):
        if device.url:
            try:
                references["kodi" if index == 0 else f"kodi-{index + 1}"] = (
                    media_server_credential_reference("kodi", device.url)
                )
            except ValueError:
                continue
    resolver = SecureCredentialResolver()
    availability: CredentialAvailability = {}
    for name, reference in references.items():
        if not reference:
            continue
        try:
            stored = resolver.resolve(reference)
            if name == "navidrome" and not stored:
                # The password 0.8.65 stored still works until a player key replaces it.
                stored = resolver.resolve(
                    navidrome_password_reference(settings.media_server_navidrome.url)
                )
            available = (
                decode_jriver_credential(stored) is not None if name == "jriver" else bool(stored)
            )
        except CredentialResolutionError:
            available = False
        availability[name] = (reference, available)
    return availability
