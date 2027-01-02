"""0.9.13: the desktop's clean-up sees what a person does on the windows, not on every widget.

Opening a page sends thousands of events (styles, layouts, painting). While the filter stood on the
whole application, each of them went through Python and waited for its lock."""

from __future__ import annotations

from collections.abc import Callable, Iterator

import pytest
import shiboken6
from PySide6.QtCore import QEvent, QMimeData, QObject, QPoint, QPointF, Qt
from PySide6.QtGui import QDragMoveEvent, QDropEvent, QWheelEvent, QWindow
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QLabel,
    QMainWindow,
    QMenu,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)
from pytestqt.qtbot import QtBot

from beatneat.ui import gui_thread_priority as priority

_KEPT: list[QWidget] = []  # qtbot holds its windows weakly
_SEEN: list[QEvent.Type] = []


class _Counting(priority._IdleCollection):
    """The clean-up, with a note of every event that its filter gets."""

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        _SEEN.append(event.type())
        return super().eventFilter(watched, event)


@pytest.fixture
def seen(qapp: QApplication, monkeypatch: pytest.MonkeyPatch) -> Iterator[list[QEvent.Type]]:
    monkeypatch.setattr(priority, "_IdleCollection", _Counting)
    monkeypatch.setattr(priority, "_TUNED", [True])
    stop = priority.track_gui_activity(qapp)
    _SEEN.clear()
    try:
        yield _SEEN
    finally:
        stop()
        _SEEN.clear()
        for window in QApplication.allWindows():
            _move(window)
        left = list(_SEEN)
        _KEPT.clear()
    assert left == [], "a window still tells a clean-up that has stopped"


def _main(qtbot: QtBot) -> QWidget:
    window = QMainWindow()
    window.setCentralWidget(QPushButton("Words"))
    qtbot.addWidget(window)
    _KEPT.append(window)
    window.show()
    return window


def _second(qtbot: QtBot) -> QWidget:
    _main(qtbot)
    return _main(qtbot)


def _dialog(qtbot: QtBot) -> QWidget:
    dialog = QDialog(_main(qtbot))
    dialog.setModal(True)
    dialog.show()
    return dialog


def _menu(qtbot: QtBot) -> QWidget:
    menu = QMenu(_main(qtbot))
    menu.addAction("One")
    menu.popup(QPoint(40, 40))
    return menu


def _open_list(qtbot: QtBot) -> QWidget:
    window = _main(qtbot)
    choice = QComboBox(window)
    choice.addItems(["One", "Two"])
    choice.show()
    choice.showPopup()
    return choice.view().window()


def _click(window: QWindow) -> None:
    QTest.mousePress(window, Qt.MouseButton.LeftButton, pos=QPoint(3, 3))


def _move(window: QWindow) -> None:
    QTest.mouseMove(window, QPoint(7, 7))


def _key(window: QWindow) -> None:
    QTest.keyPress(window, Qt.Key.Key_Shift)


def _wheel(window: QWindow) -> None:
    at = QPointF(5, 5)
    event = QWheelEvent(
        at,
        QPointF(window.mapToGlobal(at)),
        QPoint(0, 0),
        QPoint(0, 120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(window, event)


def _touch(window: QWindow) -> None:
    device = QTest.createTouchDevice()
    QTest.touchEvent(window, device).press(0, QPoint(5, 5)).commit()
    QTest.touchEvent(window, device).release(0, QPoint(5, 5)).commit()


def _drag_over(window: QWindow) -> None:
    QApplication.sendEvent(
        window,
        QDragMoveEvent(
            QPointF(5, 5).toPoint(),
            Qt.DropAction.CopyAction,
            QMimeData(),
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        ),
    )


def _drop(window: QWindow) -> None:
    QApplication.sendEvent(
        window,
        QDropEvent(
            QPointF(5, 5),
            Qt.DropAction.CopyAction,
            QMimeData(),
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        ),
    )


@pytest.mark.parametrize("act", [_click, _move, _key, _wheel, _touch, _drag_over, _drop])
@pytest.mark.parametrize("opened", [_main, _second, _dialog, _menu, _open_list])
def test_what_a_person_does_on_any_window_is_seen(
    qtbot: QtBot,
    seen: list[QEvent.Type],
    monkeypatch: pytest.MonkeyPatch,
    opened: Callable[[QtBot], QWidget],
    act: Callable[[QWindow], None],
) -> None:
    widget = opened(qtbot)
    qtbot.waitUntil(widget.isVisible)
    collector = priority._COLLECTOR[-1]
    collector.look()
    collector._last_activity = 0.0
    noted: list[bool] = []
    monkeypatch.setattr(priority.gui_yield, "note_desktop_activity", lambda: noted.append(True))
    act(widget.windowHandle())
    assert collector._last_activity > 0
    assert noted


def test_a_window_that_came_a_moment_ago_counts_before_anything_is_collected(
    qtbot: QtBot, seen: list[QEvent.Type], monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _main(qtbot)
    collector = priority._COLLECTOR[-1]
    collector.look()
    clock = [max(priority._LAST_BUILD_END, priority.monotonic()) + 100.0]
    monkeypatch.setattr(priority, "monotonic", lambda: clock[0])
    monkeypatch.setattr(priority.gc, "get_count", lambda: (0, 0, collector._threshold + 1))
    collected: list[int] = []
    monkeypatch.setattr(priority, "_collect", collected.append)
    menu = QMenu(window)
    menu.addAction("One")
    menu.popup(QPoint(40, 40))
    collector.look()
    assert collected == []
    clock[0] += priority._IDLE_SECONDS
    collector.look()
    assert collected == [2]


def test_windows_that_are_gone_or_stay_give_no_trouble(
    qtbot: QtBot, seen: list[QEvent.Type], qapp: QApplication
) -> None:
    kept = _main(qtbot)
    gone = QWidget()
    gone.show()
    collector = priority._COLLECTOR[-1]
    collector.look()
    collector.look()
    watched = collector._watched
    assert len([window for window in watched if window is kept.windowHandle()]) == 1
    handle = gone.windowHandle()
    gone.deleteLater()
    qtbot.waitUntil(lambda: not shiboken6.isValid(handle))
    collector.look()
    assert all(shiboken6.isValid(window) for window in collector._watched)
    collector.stop()
    seen.clear()
    _click(kept.windowHandle())
    assert seen == []


def test_building_and_showing_a_page_sends_nothing_through_the_filter(
    qtbot: QtBot, seen: list[QEvent.Type]
) -> None:
    window = QMainWindow()
    pages = QStackedWidget()
    pages.addWidget(QWidget())
    window.setCentralWidget(pages)
    window.setStyleSheet("QLabel { padding: 2px; }")
    qtbot.addWidget(window)
    window.resize(600, 500)
    window.show()
    qtbot.waitUntil(window.isVisible)
    QTest.qWait(1)
    priority._COLLECTOR[-1].look()
    seen.clear()

    page = QWidget()
    layout = QVBoxLayout(page)
    for number in range(300):
        layout.addWidget(QLabel(f"Line {number}"))
    pages.addWidget(page)
    pages.setCurrentWidget(page)
    for _ in range(3):
        QApplication.processEvents()
    assert page.isVisible()
    # The window itself: a wish to paint, a new size. Nothing for a part of the page.
    assert len(seen) <= 10, len(seen)
