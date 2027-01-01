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

0.9.9: ``order_focus`` puts a page whose parts come and go (``ui/tool_shell.py``) into the order in
which it is read, from its layouts. ``one_tab_stop`` and ``stop_while_it_scrolls`` keep Tab short.

0.9.10: ``leave_arrows_to_page`` is for buttons on a page that reads the arrow keys itself, and
``show_in_view`` scrolls to the control that has the focus.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import Final

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QAbstractScrollArea,
    QLayout,
    QScrollArea,
    QSplitter,
    QWidget,
)

from beatneat.ui.layout_items import layout_entries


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
        stand_in = widget.focusProxy()
        proxy = None
        if inside and stand_in is None and not _takes_focus(widget):
            proxy = first_focus_widget(widget)
        # Qt hands each policy on to the widget that stands in. A search field that is left with
        # "only with Tab" takes no click any more: a proxy of its own keeps what it had, and the
        # one for this moment comes after the policy and goes before it.
        self._kept = None if stand_in is None else (stand_in, stand_in.focusPolicy())
        if self._policy == Qt.FocusPolicy.NoFocus:
            widget.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        if proxy is not None:
            widget.setFocusProxy(proxy)
            self._proxied = True

    def restore(self) -> None:
        if self._proxied:
            self._widget.setFocusProxy(None)  # type: ignore[arg-type]  # None clears it
        if self._widget.focusPolicy() != self._policy:
            self._widget.setFocusPolicy(self._policy)
        if self._kept is not None:
            stand_in, policy = self._kept
            stand_in.setFocusPolicy(policy)


def focus_run(root: QWidget) -> Iterator[QWidget]:
    """The widgets of ``root`` that can take the focus, in the order in which they stand there,
    whenever each was made. A widget with its focus proxy inside it (tabs) stands for all that it
    holds: Qt moves them together."""

    if root.focusPolicy() != Qt.FocusPolicy.NoFocus:
        proxy = root.focusProxy()
        if proxy is None:
            yield root
        elif root.isAncestorOf(proxy):
            yield root
            return
    for part in _parts(root):
        yield from focus_run(part)


def _parts(root: QWidget) -> list[QWidget]:
    if isinstance(root, QSplitter):
        panes = (root.widget(index) for index in range(root.count()))
        return [pane for pane in panes if pane is not None]
    if isinstance(root, QScrollArea):
        held = root.widget()
        return [] if held is None else [held]
    # What lies over an empty list ("Check") is in a layout of its viewport.
    holder = root.viewport() if isinstance(root, QAbstractScrollArea) else root
    layout = holder.layout()
    return [] if layout is None else _held(layout)


def _held(layout: QLayout) -> list[QWidget]:
    found: list[QWidget] = []
    for _index, entry in layout_entries(layout):
        found.extend([entry] if isinstance(entry, QWidget) else _held(entry))
    return found


def order_focus(root: QWidget) -> None:
    """Tab goes through ``root`` as it is read: from top to bottom, a pane after its list. It
    leaves every list on the way (a table of Qt's keeps Tab for its cells, so nobody got past it);
    the arrow keys go through a list."""

    last: QWidget | None = None
    for widget in focus_run(root):
        if last is not None:
            QWidget.setTabOrder(last, widget)
        if isinstance(widget, QAbstractItemView):
            widget.setTabKeyNavigation(False)
        last = widget


def one_tab_stop(buttons: Iterable[QAbstractButton]) -> None:
    """Of buttons of which one can be chosen, Tab reaches the chosen one (none is: the first);
    the arrow keys go to the others. Qt does this only after one of them had the focus."""

    group = list(buttons)
    stop = next((button for button in group if button.isChecked()), group[0] if group else None)
    for button in group:
        policy = Qt.FocusPolicy.StrongFocus if button is stop else Qt.FocusPolicy.ClickFocus
        button.setFocusPolicy(policy)


_ARROWS: Final = frozenset({Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down})


class _ArrowsGoOn(QObject):
    """An ignored key goes on to the widgets around the button, as if the button had no use."""

    def eventFilter(self, _watched: QObject, event: QEvent) -> bool:
        if (
            event.type() != QEvent.Type.KeyPress
            or not isinstance(event, QKeyEvent)
            or event.key() not in _ARROWS
        ):
            return False
        event.ignore()
        return True


_ARROWS_GO_ON: _ArrowsGoOn | None = None


def leave_arrows_to_page(*buttons: QAbstractButton) -> None:
    """The arrow keys pass these buttons by and reach the page. Qt's own button moves the focus to
    its neighbor with them, and in a group of which one is chosen it chooses that neighbor: on a
    page where an arrow means "the copy to the right" that made a decision nobody took."""

    global _ARROWS_GO_ON
    if _ARROWS_GO_ON is None:
        _ARROWS_GO_ON = _ArrowsGoOn()
    for button in buttons:
        button.installEventFilter(_ARROWS_GO_ON)


def show_in_view(widget: QWidget) -> None:
    """Scroll until ``widget`` can be seen, in every scroll area around it from the inside out. Qt
    looks only at those that hold the control Tab comes from, so a control in another pane had the
    focus where nobody saw it. Of a widget higher than the area its top is shown."""

    area = widget.parentWidget()
    while area is not None and not area.isWindow():
        held = area.widget() if isinstance(area, QScrollArea) else None
        if isinstance(area, QScrollArea) and held is not None and held.isAncestorOf(widget):
            top = widget.mapTo(held, QPoint(0, 0))
            height = min(widget.height(), area.viewport().height())
            seen = QRect(-held.pos(), area.viewport().size())
            if not seen.contains(QRect(top.x(), top.y(), 1, max(1, height))):
                area.ensureVisible(top.x(), top.y() + height, 0, 8)
                area.ensureVisible(top.x(), top.y(), 0, 8)
        area = area.parentWidget()


def stop_while_it_scrolls(area: QScrollArea) -> None:
    """Tab stops at ``area`` only while there is something to scroll (with the arrow keys). Give
    it an accessible name: a stop without one says nothing to a screen reader."""

    bar = area.verticalScrollBar()

    def follow(least: int, most: int) -> None:
        scrolls = most > least
        area.setFocusPolicy(Qt.FocusPolicy.StrongFocus if scrolls else Qt.FocusPolicy.ClickFocus)

    bar.rangeChanged.connect(follow)
    follow(bar.minimum(), bar.maximum())


__all__ = [
    "first_focus_widget",
    "focus_run",
    "leave_arrows_to_page",
    "one_tab_stop",
    "order_focus",
    "place_in_tab_order",
    "show_in_view",
    "stop_while_it_scrolls",
]
