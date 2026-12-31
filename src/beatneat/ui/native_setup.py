"""One deferred prompt if Windows setup paused a sign-in entry and never finished."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING

from beatneat.ui.notices import show_notice

if TYPE_CHECKING:
    from PySide6.QtWidgets import QWidget


def offer_sign_in_recovery(window: QWidget) -> None:
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return
    root = Path(sys.executable).parent
    if not (root / ".beatneat-upgrade").is_file():
        return

    from PySide6.QtWidgets import QMessageBox

    from beatneat.installer.native_receipt import NativeReceipt
    from beatneat.installer.native_sign_in import (
        recover_sign_in,
        setup_active,
        sign_in_locations,
    )

    def confirm(target: Path) -> bool:
        answer = show_notice(
            "question",
            window,
            "Start the server at sign-in?",
            "Windows setup stopped after pausing your background server. Put its sign-in "
            f"shortcut back with the same settings?\n\n{target}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes and not setup_active()

    try:
        record = NativeReceipt.read(root)
        if record and record.sign_in and not setup_active():
            state, startup = sign_in_locations(record.scope)
            recover_sign_in(root, state, startup, confirm=confirm)
    except (OSError, ValueError):
        show_notice(
            "warning",
            window,
            "Check your sign-in entry",
            "Setup stopped before your server shortcut could be verified. Reopen Windows "
            "setup to recover it. For an all-users installation, use an administrator account.",
        )
