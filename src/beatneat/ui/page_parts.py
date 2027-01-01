"""Show or hide a part that its page may not have taken in yet.

Qt makes a widget without a parent a window of its own as soon as somebody shows it. On Windows
that window flashes for a moment, and the main window loses the keyboard focus. A part that is
only being built has to wait for its page instead: Qt shows it together with the page.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget


def show_part(part: QWidget, shown: bool) -> None:
    """Show or hide ``part``. One without a page is shown when its page takes it in and shows."""

    if shown and part.parentWidget() is None:
        # Takes back an earlier ``hide()``, which would keep the part hidden in its page as well.
        part.setAttribute(Qt.WidgetAttribute.WA_WState_ExplicitShowHide, False)
        return
    part.setVisible(shown)
