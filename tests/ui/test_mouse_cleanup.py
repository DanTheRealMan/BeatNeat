"""A double click in one offscreen test must not hold up Activity in the next."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget


def test_double_click_without_an_explicit_release(qapp: QApplication) -> None:
    widget = QWidget()
    QTest.mouseDClick(widget, Qt.MouseButton.LeftButton)
    assert QGuiApplication.mouseButtons() & Qt.MouseButton.LeftButton


def test_the_next_test_starts_with_no_button_held(qapp: QApplication) -> None:
    assert QGuiApplication.mouseButtons() == Qt.MouseButton.NoButton
