"""Show a sample command change without discovering or opening any AI apps."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Never

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QApplication, QWidget

from beatneat.installer.ai_apps import _renewal
from beatneat.ui.earlier_commands import EarlierCommands


def _no_apps() -> Never:
    raise RuntimeError("The guide can only preview a command.")


def capture(root: Path, save: Callable[[QWidget, str], None]) -> None:
    """Use the same command recognition and review dialog as Settings."""
    earlier = {}
    for app, command, args in (
        ("claude_app", "mp3-cleaner.exe", ["automation", "mcp"]),
        ("codex", "python", ["-m", "mp3_cleaner", "automation", "mcp"]),
    ):
        entry = {"command": command, "args": args}
        preview = _renewal(app, root / app, {"music": entry})
        if preview is None:
            raise RuntimeError("The sample command is no longer eligible for a change.")
        earlier[app] = preview

    parent = QWidget()
    dialog = EarlierCommands(_no_apps, earlier, parent)
    try:
        dialog.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        dialog.resize(600, dialog.heightForWidth(600))
        dialog.show()
        save(dialog, "earlier-commands")
    finally:
        dialog.close()
        parent.deleteLater()
        QApplication.sendPostedEvents(parent, QEvent.Type.DeferredDelete)
