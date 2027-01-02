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


def show_with_page(part: QWidget, shown: bool) -> None:
    """``show_part`` for the parts of a tool page: one whose page is not in view waits for it too.

    Shown at once, Qt styles and measures the whole part, and again each time that the part or its
    page finds its place. That was most of the time in which the Sound workshop opened. It sends
    no show or hide event now: a part whose surroundings wait for one needs ``show_part``."""

    page = part.parentWidget()
    if page is None or part.isWindow() or page.isVisible() or part.isVisible():
        show_part(part, shown)
        return
    _set_out(part, not shown)
    part.updateGeometry()
    if (rows := page.layout()) is not None:
        rows.invalidate()


def keep_out(part: QWidget) -> None:
    """Keep ``part`` out of view while it is being built in its place. ``hide()`` would send it a
    hide event, and it does not have its own parts yet."""

    _set_out(part, True)


def _set_out(part: QWidget, out: bool) -> None:
    part.setAttribute(Qt.WidgetAttribute.WA_WState_ExplicitShowHide, out)
    part.setAttribute(Qt.WidgetAttribute.WA_WState_Hidden, out)
