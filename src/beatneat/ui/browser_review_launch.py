"""The desktop's Open Review in a browser (0.8.62, T0913).

The desktop asks the local automation API server, through its published user-only connection
and full-access token, for a one-time launch (``automation/browser_review/broker``) on a worker
thread, then hands the address to the operating system's URL opener. The address carries the
one-time code in its fragment: it is never shown, logged or kept. Sign out all browser sessions
asks the same server to end them.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QMessageBox, QWidget

from beatneat.application.library_version import NEWER_LIBRARY_MESSAGE, NewerLibraryError
from beatneat.automation.browser_review.broker import Launch
from beatneat.ui import windows_hello
from beatneat.ui.action_availability import report_blocker, waits_for
from beatneat.ui.notices import show_notice
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.toast import CompletionMessage

if TYPE_CHECKING:
    from beatneat.automation.desktop_server import DesktopServer


UNAVAILABLE = (
    "Review in a browser needs the background server running with Review in a browser on "
    "(Settings > Automation > Automation access). Start or restart the server, then try again."
)


class BrowserReviewLauncher(QObject):
    """Open Review in a browser, and sign out every browser session, from the desktop."""

    def __init__(
        self,
        parent: QObject,
        settings: Callable[[], Any],
        show: Callable[[CompletionMessage], object],
        *,
        open_url: Callable[[QUrl], bool] = QDesktopServices.openUrl,
        connect_writer: Callable[[], DesktopServer | None] = lambda: None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._show = show
        self._open_url = open_url
        self._connect_writer = connect_writer
        self._window = parent if isinstance(parent, QWidget) else None
        self._desktop: tuple[DesktopServer, str] | None = None
        self._until = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(1800)
        self._timer.timeout.connect(self._poll_verification)
        self._verification = TaskRunner(self)
        self._verification.succeeded.connect(self._verify_pending)
        self._verification.failed.connect(self._verification_unavailable)
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._done)
        self._runner.failed.connect(self._failed)

    @property
    def busy(self) -> bool:
        return self._runner.busy

    def busy_reason(self) -> str:
        if not self._runner.busy:
            return ""
        if self._runner.phase == "sign_out":
            return waits_for("signing out browser sessions")
        return waits_for("opening Review in the browser")

    def _show_blocker(self, reason: str) -> None:
        self._show(CompletionMessage("Review in a browser", reason))

    def open_review(self) -> bool:
        """Ask for a launch off the GUI thread; the browser opens when it arrives."""

        from beatneat.automation.browser_review.broker import (
            request_apply_launch,
            request_launch,
        )
        from beatneat.automation.desktop_server import DesktopServerUnavailable

        if report_blocker(self.busy_reason(), self._show_blocker):
            return False
        settings = self._settings()
        self._clear_verification()
        allow = (
            self._window is not None
            and settings.browser_review_mode == "decisions"
            and settings.browser_review_apply_enabled
            and settings.browser_review_apply_verification != "disabled"
        )

        def launch(_progress: object) -> tuple[Launch, DesktopServer | None] | None:
            if allow:
                try:
                    writer = self._connect_writer()
                    if writer is not None:
                        return (
                            request_apply_launch(writer, hello_available=windows_hello.supported()),
                            writer,
                        )
                except DesktopServerUnavailable:
                    pass
            try:
                return request_launch(settings), None
            except NewerLibraryError:
                return None

        return self._runner.start("open", launch)

    def sign_out_all(self) -> bool:
        from beatneat.automation.browser_review.broker import SIGN_OUT_ROUTE, call_from
        from beatneat.automation.desktop_server import read_publication

        if report_blocker(self.busy_reason(), self._show_blocker):
            return False
        settings = self._settings()

        def work(_progress: object) -> dict[str, Any]:
            published = read_publication(settings)
            return call_from(published.endpoint, published.access, "POST", SIGN_OUT_ROUTE)

        self._clear_verification()
        return self._runner.start("sign_out", work)

    def _clear_verification(self) -> None:
        self._desktop = None
        self._timer.stop()
        self._verification.discard()

    def _poll_verification(self) -> None:
        from beatneat.automation.browser_review.broker import request_apply_challenge

        if self._desktop is None or time.monotonic() >= self._until:
            self._clear_verification()
            return
        if self._verification.busy:
            return
        writer, proof = self._desktop
        self._verification.start("read", lambda _progress: request_apply_challenge(writer, proof))

    def _verify_pending(self, phase: str, result: object) -> None:
        from beatneat.automation.browser_review.broker import request_apply_challenge

        desktop, window = self._desktop, self._window
        if phase != "read" or desktop is None or window is None or not isinstance(result, dict):
            return
        challenge = result.get("challenge")
        count = result.get("count")
        selection = result.get("selection")
        mode = result.get("verification")
        if (
            not isinstance(challenge, str)
            or type(count) is not int
            or not 1 <= count <= 256
            or not isinstance(selection, list)
            or not all(isinstance(item, str) for item in selection)
            or mode not in {"hello", "desktop"}
        ):
            return

        summary = [item.replace("\r", " ").replace("\n", " ") for item in selection[:3]]
        message = f"Verify browser Apply for {count} approved track{'' if count == 1 else 's'}."
        if summary:
            message += "\n\n" + "\n".join(summary)
        if count > len(summary):
            message += f"\nAnd {count - len(summary)} more."
        writer, proof = desktop
        hwnd = int(window.winId())
        approved = False
        if mode == "desktop":
            # Stop polling while a modal dialog runs its own event loop.
            self._timer.stop()
            dialog = show_notice("box", window)
            dialog.setWindowTitle("Verify browser Apply")
            dialog.setTextFormat(Qt.TextFormat.PlainText)
            dialog.setText(message)
            dialog.setInformativeText("Return to the browser to confirm and apply the preview.")
            dialog.setStandardButtons(
                QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel
            )
            dialog.setDefaultButton(QMessageBox.StandardButton.Cancel)
            approved = dialog.exec() == int(QMessageBox.StandardButton.Ok)
            if self._desktop is not desktop:
                return
            self._timer.start()

        def reply(_progress: object) -> bool:
            accepted = windows_hello.verify(hwnd, message) if mode == "hello" else approved
            request_apply_challenge(writer, proof, challenge=challenge, approved=accepted)
            return accepted

        self._verification.start("reply", reply)

    def _verification_unavailable(self, _phase: str, _message: str) -> None:
        self._clear_verification()
        self._show(
            CompletionMessage(
                "Browser Apply",
                "Verification is unavailable. Open Review again or apply files in the desktop.",
            )
        )

    def _done(self, phase: str, result: object) -> None:
        if phase == "open" and result is None:
            self._show(CompletionMessage("Review in a browser", NEWER_LIBRARY_MESSAGE))
            return
        if phase == "open" and isinstance(result, tuple):
            launch, writer = result
            if not self._open_url(QUrl(launch.url)):
                self._show(CompletionMessage("Review in a browser", "No browser could be opened."))
                return
            if writer is not None and launch.desktop_review and "apply" in launch.permissions:
                self._desktop = (writer, launch.desktop_review)
                self._until = (
                    time.monotonic() + self._settings().browser_review_session_hours * 3600
                )
                self._timer.start()
            self._show(
                CompletionMessage(
                    "Review in a browser",
                    "Opened in your browser. Select Open Review there within a minute.",
                )
            )
            return
        count = int(result.get("signed_out", 0)) if isinstance(result, dict) else 0
        self._show(
            CompletionMessage(
                "Review in a browser",
                f"Signed out {count} browser session{'' if count == 1 else 's'}.",
            )
        )

    def _failed(self, _phase: str, _message: str) -> None:
        # The server's own words are never shown: they could name an address.
        self._show(CompletionMessage("Review in a browser", UNAVAILABLE))


__all__ = ["UNAVAILABLE", "BrowserReviewLauncher"]
