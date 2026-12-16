"""Render BeatNeat's status menu from an in-memory observation, without a tray host."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtWidgets import QWidget

from beatneat.application.run_names import run_kind
from beatneat.application.service_control import Instance, Observation, Snapshot, Work, present
from beatneat.ui.tray import Menu


def capture(root: Path, save: Callable[[QWidget, str], None]) -> None:
    """Show a menu-managed server partway through a synthetic file check."""
    from scripts.guide_widgets import _close, _show, _wait_for_layout

    job = Work(
        running=1,
        waiting=1,
        job=run_kind("library.manifest.verify").name,
        done=3600,
        total=6000,
        eta_seconds=120,
    )
    server = Instance(77, 90, "1" * 32, "a" * 64, 18766, "menu")
    observation = Observation(server, Snapshot(sequence=1, writer="server", work=job))
    menu = Menu(dispatch=lambda *_: None)
    try:
        menu.update_view(present(observation))
        menu.ensurePolished()
        size = menu.sizeHint()
        _show(menu, size.width(), size.height())
        menu.setActiveAction(menu.stop)
        _wait_for_layout(menu, "status-icon")
        if any(
            not menu.rect().contains(menu.actionGeometry(item))
            for item in menu.actions()
            if item.isVisible() and not item.isSeparator()
        ):
            raise RuntimeError("The status menu does not fit in the picture.")
        save(menu, "status-icon")
    finally:
        _close(menu)
