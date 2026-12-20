"""Where widgets built after their window go in the Tab order (0.8.x, faster start-up).

A widget tree placed into a window that is already built joins the window's focus chain at its
end. The pages built on first open (``ui/lazy_pages.py``) and the sections of Help's guide
(``ui/documentation_workspace.py``) are moved to where they would have been had they been built
with the window, so Tab moves through the window in reading order.

The chain is never walked from Python: walking it (``nextInFocusChain``) makes PySide keep
wrappers of Qt's internal widgets (a table's header, a scroll bar) alive after Qt deletes them,
and a later widget at the same address is then found as the wrong object (see
``ui/setting_info._tab_targets``). Qt moves the run itself: ``QWidget.setTabOrder`` moves a
compound widget (one whose focus proxy is inside it) together with every widget of its run, so
the tree is made a compound for the move (its first focusable widget is its focus proxy) and is
put back afterwards.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget


def _takes_focus(widget: QWidget) -> bool:
    return widget.focusPolicy() != Qt.FocusPolicy.NoFocus and widget.focusProxy() is None


def first_focus_widget(root: QWidget) -> QWidget | None:
    """``root`` when it takes the focus, else the first widget inside it that does
    (``findChildren`` order)."""

    if _takes_focus(root):
        return root
    return next((widget for widget in root.findChildren(QWidget) if _takes_focus(widget)), None)


def place_in_tab_order(root: QWidget, after: QWidget, *, after_inside: bool = False) -> None:
    """Move ``root`` and the widgets inside it to just after ``after`` in the Tab order.

    ``after_inside``: after the last widget inside ``after`` that takes the focus (the guide's
    previous section), not after ``after`` itself (a page's stand-in, the guide's content)."""

    if first_focus_widget(root) is None:
        return  # nothing inside takes the focus: nothing to move
    moved = _Compound(root, inside=True)
    anchor = _Compound(after, inside=after_inside)
    try:
        QWidget.setTabOrder(after, root)
    finally:
        moved.restore()
        anchor.restore()


class _Compound:
    """A widget given a focus policy (and, ``inside``, its first focusable widget as its focus
    proxy) for one ``setTabOrder``, then put back."""

    def __init__(self, widget: QWidget, *, inside: bool) -> None:
        self._widget = widget
        self._policy = widget.focusPolicy()
        self._proxied = False
        if inside and widget.focusProxy() is None and not _takes_focus(widget):
            proxy = first_focus_widget(widget)
            if proxy is not None:
                widget.setFocusProxy(proxy)
                self._proxied = True
        if self._policy == Qt.FocusPolicy.NoFocus:
            widget.setFocusPolicy(Qt.FocusPolicy.TabFocus)

    def restore(self) -> None:
        if self._proxied:
            self._widget.setFocusProxy(None)  # type: ignore[arg-type]  # None clears it
        if self._widget.focusPolicy() != self._policy:
            self._widget.setFocusPolicy(self._policy)


__all__ = ["first_focus_widget", "place_in_tab_order"]
