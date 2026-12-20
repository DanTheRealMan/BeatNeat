"""Coalesce layout changes and run them after Qt finishes delivering geometry events."""

from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QTimer, Slot
from PySide6.QtWidgets import QApplication, QStyle, QWidget


def deferred_layout_timer(owner: QWidget, update: Callable[[], None]) -> QTimer:
    # A layout mutation inside resizeEvent can synchronously reactivate its parent layout.
    # The owned, single-shot timer also drops a scheduled update if the widget is destroyed.
    timer = QTimer(owner)
    timer.setSingleShot(True)
    timer.setInterval(0)
    timer.timeout.connect(update)
    return timer


class DeferredSteps(QObject):
    """Run one small piece of GUI work on each timer delivery."""

    def __init__(self, owner: QObject) -> None:
        super().__init__(owner)
        self._steps: Generator[None, None, None] | None = None
        self._inside_step = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._advance)

    def replace(self, steps: Generator[None, None, None]) -> None:
        self.clear()
        self._steps = steps
        self._timer.start()

    def clear(self) -> None:
        self._timer.stop()
        steps, self._steps = self._steps, None
        if steps is not None and not self._inside_step:
            steps.close()

    @Slot()
    def _advance(self) -> None:
        steps = self._steps
        if steps is None:
            return
        self._inside_step = True
        try:
            next(steps)
        except StopIteration:
            if self._steps is steps:
                self._steps = None
        finally:
            self._inside_step = False
        if self._steps is not steps:
            steps.close()
        if self._steps is not None:
            self._timer.start()


def width_with_scrollbar_room(widget: QWidget, width: int) -> int:
    """Reserve room when the taller, wide form can bring back a vertical scrollbar."""
    extent = widget.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent, None, widget)
    return width + extent + 2


def settle_layout_requests(root: QWidget, *, passes: int = 1) -> int:
    """Deliver the layout requests posted to ``root`` and its widgets now; return how many
    widgets were visited.

    Each widget's requests are sent before its parent's (the reverse of ``findChildren``'s
    order, which lists a widget before its descendants), so a child that takes a new size
    posts its parent's request and the parent's turn comes later in the same pass: one pass
    settles the part of the window under ``root`` (0.8.61; 0.8.60 sent the whole
    application's posted requests three times, which made each Settings resize step slower
    once every group had been opened)."""

    widgets = [*reversed(root.findChildren(QWidget)), root]
    for _pass in range(max(1, passes)):
        for widget in widgets:
            QCoreApplication.sendPostedEvents(widget, QEvent.Type.LayoutRequest)
    return len(widgets)


@contextmanager
def showing_together(container: QWidget, *, enabled: bool = True) -> Iterator[bool]:
    """Show the widgets a block makes visible inside ``container`` at once (0.8.61).

    Qt lays out every shown ancestor of a hidden widget at once when it is shown, so a block
    that shows ten new rows inside a shown page lays the whole page out ten times (Home's cards
    on their first facts: seconds while the start-up reads hold the interpreter). While the
    block runs, ``container`` is hidden; it is shown again at the end, which lays the page out
    once. Nothing changes when the container is hidden already, when ``enabled`` is False, or
    when the keyboard focus is inside it (hiding would move the focus). Yields whether it
    batched."""

    focus = QApplication.focusWidget()
    batch = (
        enabled
        and container.isVisible()
        and not (focus is not None and (focus is container or container.isAncestorOf(focus)))
    )
    if batch:
        container.setVisible(False)
    try:
        yield batch
    finally:
        if batch:
            container.setVisible(True)


__all__ = [
    "DeferredSteps",
    "deferred_layout_timer",
    "settle_layout_requests",
    "showing_together",
    "width_with_scrollbar_room",
]
