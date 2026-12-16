"""0.8.59 integration: a tour stop whose control a layout change moves out of view.

Home's cards fill in as its read lands, which can happen while the tour shows a Home stop: the
Library quality card grows and pushes Your decisions below the scroll area's view. The tour lays
out what is pending, scrolls the control back in and rings it again.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QPoint, QRect
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui.tour import GuidedTour, MemoryTourProgressStore
from beatneat.ui.tour_steps import TourStep


def _rect_in(widget: QWidget, window: QWidget) -> QRect:
    return QRect(widget.mapTo(window, QPoint(0, 0)), widget.size())


def test_a_stop_pushed_out_of_view_is_scrolled_back_and_ringed(qtbot: Any) -> None:
    host = QMainWindow()
    qtbot.addWidget(host)
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    content = QWidget()
    layout = QVBoxLayout(content)
    spacer = QWidget()
    spacer.setFixedHeight(100)
    layout.addWidget(spacer)
    target = QPushButton("Your decisions")
    target.setObjectName("movingTarget")
    target.setFixedHeight(120)
    layout.addWidget(target)
    layout.addStretch(1)
    scroll.setWidget(content)
    host.setCentralWidget(scroll)
    host.resize(800, 500)
    host.show()
    qtbot.waitExposed(host)

    def reveal(widget: QWidget) -> None:
        scroll.ensureWidgetVisible(widget, 24, 48)

    tour = GuidedTour(
        host,
        (TourStep("moving", "movingTarget", "Moving", "Pushed down."),),
        store=MemoryTourProgressStore(),
        reveal=reveal,
    )
    assert tour.start()
    assert tour.ring.geometry().contains(_rect_in(target, host).center())

    # A card above the control fills in: the control moves well below the view.
    spacer.setFixedHeight(1400)
    qtbot.waitUntil(lambda: target.y() > 1400)
    qtbot.waitUntil(lambda: scroll.verticalScrollBar().value() > 0)
    QApplication.processEvents()
    assert host.rect().contains(_rect_in(target, host).center())
    assert tour.ring.isVisible()
    assert tour.ring.geometry().contains(_rect_in(target, host).center())
