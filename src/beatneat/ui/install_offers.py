"""Offer setup repairs on the desktop. Only an explicit choice starts a guided change."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING

from beatneat.ui.closing import accepted
from beatneat.ui.notices import show_notice

if TYPE_CHECKING:
    from PySide6.QtWidgets import QPushButton

    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.service_task import TaskRunner


_TITLE = "Give the shortcuts and the command the new name"
_DETAILS = (
    "BeatNeat can rename the app shortcuts and any server sign-in entry that guided setup "
    "manages. Setup removes its old commands. Use beatneat instead of mp3-cleaner and "
    "beatneat-setup instead of mp3-cleaner-setup. "
    + (
        "Open beatneat-addons.command instead of mp3-cleaner-addons.command. "
        if sys.platform == "darwin"
        else ""
    )
    + "Your settings and music stay as they are.\n\n"
    "You can also do this later in Settings > Updates and diagnostics > Diagnostics and "
    "maintenance."
)


class InstallOffers:
    """Share one offer and one worker between the first start and the lazy Settings page."""

    def __init__(self, window: MainWindow, data_dir: Path | None) -> None:
        self._window = window
        self._data_dir = data_dir
        self._runner: TaskRunner | None = None
        self._button: QPushButton | None = None
        self._asking = False

    @property
    def busy(self) -> bool:
        return self._runner is not None and self._runner.busy

    def on_startup(self) -> None:
        if self._window._safe_mode or self._data_dir is None or not self._window.isVisible():
            return
        from PySide6.QtWidgets import QApplication

        if QApplication.activeModalWidget() is not None:
            from PySide6.QtCore import QTimer

            QTimer.singleShot(1_000, self._window, self.on_startup)
            return
        if getattr(sys, "frozen", False):
            if sys.platform == "win32":
                from beatneat.ui.native_setup import offer_sign_in_recovery

                offer_sign_in_recovery(self._window)
            return
        self._offer(first_start=True)

    def _tasks(self) -> TaskRunner:
        from beatneat.ui.service_task import TaskRunner

        if self._runner is None:
            self._runner = TaskRunner(self._window)
            self._runner.succeeded.connect(self._done)
            self._runner.failed.connect(self._failed)
        return self._runner

    def _command_marker(self) -> Path | None:
        from PySide6.QtWidgets import QApplication

        from beatneat import platform_paths

        if (
            self._window._safe_mode
            or self._data_dir is None
            or not self._window.isVisible()
            or not platform_paths.has_admitted_paths()
            or self._data_dir != platform_paths.platform_data_dir()
        ):
            return None
        marker = self._data_dir / "beatneat-previous-commands-checked"
        if marker.exists() or marker.is_symlink():
            return None
        if self.busy or self._asking or QApplication.activeModalWidget() is not None:
            from PySide6.QtCore import QTimer

            QTimer.singleShot(1_000, self._window, self.check_earlier_commands)
            return None
        return marker

    def check_earlier_commands(self) -> None:
        """Check once after the command change, away from the UI and without launching an app."""
        if self._command_marker() is None:
            return
        from beatneat.installer import system

        self._tasks().start(
            "earlier-commands",
            lambda _progress: system.apps_on_this_computer().look_for_review()[1],
        )

    def _offer_commands(self, earlier: object) -> None:
        # Do not consume the offer while another dialog is open, after a close,
        # or if the worker failed. A competing window can win this race.
        marker = self._command_marker()
        if marker is None or not isinstance(earlier, dict):
            return
        try:
            marker.touch(mode=0o600, exist_ok=False)
        except OSError:
            return
        if not earlier:
            return
        from PySide6.QtWidgets import QMessageBox

        count = len(earlier)
        title = "One AI app still starts the old command."
        if count > 1:
            number = "Two" if count == 2 else str(count)
            title = f"{number} AI apps still start the old command."
        dialog = show_notice("box", self._window)
        dialog.setWindowTitle("BeatNeat")
        dialog.setText(title)
        dialog.setInformativeText(
            "Switch to the beatneat command to reconnect. You can review the commands now or "
            "later in Settings > AI providers > AI apps."
        )
        review = dialog.addButton("Review earlier commands…", QMessageBox.ButtonRole.AcceptRole)
        later = dialog.addButton("Later", QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(later)
        dialog.setEscapeButton(later)
        dialog.exec()
        accepted = dialog.clickedButton() is review
        dialog.deleteLater()
        if accepted and self._window.isVisible() and not self._window._safe_mode:
            from beatneat.installer import system
            from beatneat.ui.earlier_commands import EarlierCommands

            EarlierCommands(system.apps_on_this_computer, earlier, self._window).open()

    def _pending(self) -> bool:
        if self._window._safe_mode or self._data_dir is None or getattr(sys, "frozen", False):
            return False
        from beatneat.installer.guided_names import guided_rename_pending

        try:
            return guided_rename_pending()
        except (OSError, RuntimeError):
            return False

    def incomplete_button(self) -> QPushButton | None:
        from beatneat import platform_paths
        from beatneat.application.incomplete_move_backup import has_pending

        if self._window._safe_mode or not self._data_dir or not platform_paths.has_admitted_paths():
            return None
        if not has_pending(self._data_dir):
            return None
        from beatneat.ui.incomplete_move_backup import review_button

        return review_button(
            self._data_dir, can_change=lambda: self._window.database_writer_state == "ready"
        )

    def move_button(self) -> QPushButton | None:
        from beatneat import platform_paths

        if self._window._safe_mode or not self._data_dir or not platform_paths.has_admitted_paths():
            return None
        from PySide6.QtWidgets import QPushButton

        from beatneat.application import data_move_start

        old, new = (p.data_dir for p in platform_paths.platform_data_families())
        item = data_move_start.available(old, new)
        if item is None or item.source != self._data_dir:
            return None
        label = "Move back at next start…" if item.back else "Move library data at next start…"
        button = QPushButton(label)
        button.setObjectName("moveLibraryDataButton")
        button.setAccessibleName(label)
        button.setMinimumHeight(28)
        button.setToolTip("Review both folders at the next start. Nothing moves until you agree.")

        def request() -> None:
            try:
                data_move_start.request(old, new)
            except (OSError, platform_paths.DataFolderStartupError) as exc:
                from beatneat.application.data_move import TemporaryMoveError

                self._window.status_label.setText(
                    str(exc)
                    if isinstance(exc, TemporaryMoveError)
                    else "Check the library folders and try again."
                )
            else:
                self._window.status_label.setText(
                    "Close BeatNeat and its server and apps. Reopen BeatNeat to review the move."
                )
                button.setEnabled(False)

        button.clicked.connect(request)
        return button

    def settings_button(self) -> QPushButton | None:
        if not self._pending():
            return None
        from PySide6.QtWidgets import QPushButton

        button = QPushButton("Rename shortcuts and command…")
        button.setObjectName("renameGuidedEntriesButton")
        button.setAccessibleName(_TITLE)
        button.setToolTip(_DETAILS)
        button.setMinimumHeight(24)
        button.setEnabled(not self.busy)
        button.clicked.connect(self._offer)
        self._button = button
        return button

    def _nothing_to_rename(self) -> None:
        if self._button is not None:
            self._button.hide()
        self._window.status_label.setText("BeatNeat found no shortcuts or command to rename.")

    def _offer(self, *, first_start: bool = False) -> None:
        if self.busy or self._asking:
            self._window.status_label.setText("The shortcuts and the command are being renamed.")
            return
        if self._data_dir is None or not self._pending():
            if not first_start:
                self._nothing_to_rename()
            return
        # The desktop already verified this directory. The empty marker remembers only
        # that we asked. It never authorizes a write or blocks the Settings action.
        try:
            (self._data_dir / "beatneat-guided-names-offered").touch(mode=0o600, exist_ok=False)
        except OSError:
            if first_start:
                return
        self._asking = True
        try:
            accepted = self._confirm()
        finally:
            self._asking = False
        if not accepted:
            return
        if not self._pending():
            self._nothing_to_rename()
            return
        from beatneat.installer.guided_names import rename_guided_entries

        if self._tasks().start("rename", lambda _progress: rename_guided_entries()):
            if self._button is not None:
                self._button.setEnabled(False)
            self._window.status_label.setText("Updating shortcuts and commands…")

    def sign_in_button(self) -> QPushButton | None:
        from beatneat.installer import sign_in_settings

        if self._window._safe_mode or not self._data_dir or not sign_in_settings.supported():
            return None
        from PySide6.QtWidgets import QPushButton

        button = QPushButton("BeatNeat at sign-in…")
        button.setAccessibleName("BeatNeat at sign-in")
        button.setMinimumHeight(28)
        button.setObjectName("beatNeatSignInButton")
        button.clicked.connect(self._read_sign_in)
        return button

    def _read_sign_in(self) -> None:
        from beatneat.installer import sign_in_settings

        if self._window._safe_mode:
            self._window.status_label.setText("Sign-in choices are unavailable in Safe Mode.")
            return
        if self._asking:
            self._window.status_label.setText(
                "Finish the open setup dialog before reviewing your sign-in choices."
            )
            return
        if self.busy:
            self._window.status_label.setText("Wait for setup to finish, then try again.")
            return
        if self._tasks().start("sign-in-review", lambda _progress: sign_in_settings.read()):
            self._window.status_label.setText("Checking your sign-in choices…")

    def _review_sign_in(self, initial: object) -> None:
        from beatneat.installer import sign_in_settings
        from beatneat.ui.sign_in_settings import SignInDialog

        if not isinstance(initial, sign_in_settings.Selection) or self._runner is None:
            return
        if self._window._safe_mode or not self._window.isVisible():
            return
        dialog = SignInDialog(self._window, initial)
        self._asking = True
        try:
            if not accepted(dialog):
                self._window.status_label.setText("Your sign-in choices are unchanged.")
                return
            choice = dialog.choice()
        finally:
            self._asking = False
            dialog.deleteLater()
        if self._runner.start(
            "sign-in-save", lambda _progress: sign_in_settings.apply(initial, choice)
        ):
            self._window.status_label.setText("Saving your sign-in choices…")

    def _confirm(self) -> bool:
        from PySide6.QtWidgets import QMessageBox

        dialog = show_notice("box", self._window)
        dialog.setWindowTitle("BeatNeat")
        dialog.setText(_TITLE)
        dialog.setInformativeText(_DETAILS)
        apply = dialog.addButton("Use BeatNeat", QMessageBox.ButtonRole.AcceptRole)
        later = dialog.addButton("Later", QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(later)
        dialog.setEscapeButton(later)
        dialog.exec()
        accepted = dialog.clickedButton() is apply
        dialog.deleteLater()
        return accepted

    def _done(self, _phase: str, _result: object) -> None:
        if _phase == "earlier-commands":
            self._offer_commands(_result)
            return
        if _phase == "sign-in-review":
            self._review_sign_in(_result)
            return
        if _phase == "sign-in-save":
            self._window.status_label.setText("Saved your choices for the next sign-in.")
            return
        if self._button is not None:
            self._button.hide()
        message = "Guided setup now uses the BeatNeat name."
        if isinstance(_result, tuple) and _result:
            message += " Left your changed shortcuts in place at " + ", ".join(_result) + "."
        self._window.status_label.setText(message)

    def _failed(self, _phase: str, message: str) -> None:
        if _phase == "earlier-commands":
            # A first-start read is optional. Settings can retry with an explicit review.
            return
        from PySide6.QtCore import Qt

        from beatneat.ui.window_text import safe_status_error

        if self._button is not None:
            self._button.setEnabled(True)
        title = "BeatNeat couldn't finish updating the shortcuts and command."
        if _phase.startswith("sign-in-"):
            title = "BeatNeat couldn't verify your sign-in choices."
        self._window.status_label.setText(title)
        dialog = show_notice("box", self._window)
        dialog.setWindowTitle("BeatNeat")
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(title)
        dialog.setInformativeText(
            safe_status_error(message) + "\n\nTry again in Settings > Updates and diagnostics."
        )
        dialog.exec()
        dialog.deleteLater()
