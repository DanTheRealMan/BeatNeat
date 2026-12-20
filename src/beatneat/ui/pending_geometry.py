"""Deliver the window's pending move and resize events a turn at a time (0.8.35, part QA).

Qt lays out a hidden page when its layout is asked for, but sends its widgets their move and
resize events only when they are shown: until then each one is pending
(``WA_PendingMoveEvent``, ``WA_PendingResizeEvent``). Before it renders a shown widget into a
pixmap (a graphics effect painting its widget, ``QWidget.grab``), Qt delivers every pending event
of the whole window at once, the pages never shown and the hidden dialogs among them: on the
production copy, 13,000 events and 0.3-0.75 s on the GUI thread in the first open of Analytics
(a chart card's loading effect); a toast's shadow is drawn the same way.

``PendingGeometry`` delivers them ahead, ``TURN_SECONDS`` per event-loop turn, once the window has
settled after start-up: the same events in the same order (each widget before its children), so
a page shown later, and a render, find nothing left to deliver. A widget deleted meanwhile is
passed over; events that become pending later are delivered by Qt as before.
"""

from __future__ import annotations

import time
from typing import Final

import shiboken6
from PySide6.QtCore import QCoreApplication, QObject, QSize, Qt, QTimer
from PySide6.QtGui import QMoveEvent, QResizeEvent
from PySide6.QtWidgets import QWidget

# How long one event-loop turn delivers events (the window answers in between).
TURN_SECONDS: Final = 0.012


def deliver_pending(widget: QWidget) -> bool:
    """Send ``widget`` its pending move and resize events as Qt does before it shows or renders
    it; True when it had any."""

    delivered = False
    if widget.testAttribute(Qt.WidgetAttribute.WA_PendingMoveEvent):
        position = widget.pos()
        QCoreApplication.sendEvent(widget, QMoveEvent(position, position))
        widget.setAttribute(Qt.WidgetAttribute.WA_PendingMoveEvent, False)
        delivered = True
    if shiboken6.isValid(widget) and widget.testAttribute(Qt.WidgetAttribute.WA_PendingResizeEvent):
        QCoreApplication.sendEvent(widget, QResizeEvent(widget.size(), QSize()))
        widget.setAttribute(Qt.WidgetAttribute.WA_PendingResizeEvent, False)
        delivered = True
    return delivered


class PendingGeometry(QObject):
    """Delivers a window's pending move and resize events, ``TURN_SECONDS`` per turn."""

    def __init__(self, window: QWidget) -> None:
        super().__init__(window)
        self.setObjectName("mp3PendingGeometry")
        self._window = window
        self._stack: list[QWidget] = []
        self.delivered = 0
        self.visited = 0
        self.turns = 0
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self._deliver_some)

    @property
    def active(self) -> bool:
        return bool(self._stack)

    def start(self) -> None:
        """Walk the window again from the top (each widget before its children)."""

        self._stack = [self._window]
        self._timer.start()

    def finish_now(self) -> None:
        """Deliver everything left at once (tests)."""

        self._timer.stop()
        self._deliver(None)

    def _deliver_some(self) -> None:
        self.turns += 1
        self._deliver(time.perf_counter() + TURN_SECONDS)
        if self._stack:
            self._timer.start()

    def _deliver(self, deadline: float | None) -> None:
        stack = self._stack
        while stack:
            widget = stack.pop()
            if not shiboken6.isValid(widget):
                continue
            self.visited += 1
            if deliver_pending(widget):
                self.delivered += 1
            if not shiboken6.isValid(widget):
                continue
            children = [
                child
                for child in widget.children()
                if isinstance(child, QWidget) and shiboken6.isValid(child)
            ]
            # Popped from the end: the first child is delivered first, as Qt's recursion does.
            stack.extend(reversed(children))
            if deadline is not None and time.perf_counter() >= deadline:
                break


def pending_geometry(window: QWidget) -> PendingGeometry:
    """The window's ``PendingGeometry`` (made on first use)."""

    found = window.findChild(PendingGeometry, "mp3PendingGeometry")
    return found if isinstance(found, PendingGeometry) else PendingGeometry(window)


__all__ = ["TURN_SECONDS", "PendingGeometry", "deliver_pending", "pending_geometry"]
