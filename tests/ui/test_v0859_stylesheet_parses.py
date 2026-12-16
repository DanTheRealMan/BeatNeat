"""The window's style sheet parses in both themes (0.8.59).

A merge left an unclosed Review rule in the 0.8.58 integration; Qt then refused the whole
application style sheet ("Could not parse application stylesheet") and every card lost its
colours. Qt only says so in a warning, so this test listens for it.
"""

from __future__ import annotations

from typing import Any

import pytest
from PySide6.QtCore import QtMsgType, qInstallMessageHandler
from PySide6.QtWidgets import QLabel

from beatneat.ui.appearance import keyed_window_stylesheet
from beatneat.ui.theme import stylesheet_for_theme


@pytest.mark.parametrize("theme", ["light", "midnight"])
def test_the_window_style_sheet_parses(qtbot: Any, theme: str) -> None:
    warnings: list[str] = []

    def listen(kind: QtMsgType, _context: object, message: str) -> None:
        if kind in (QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg):
            warnings.append(message)

    previous = qInstallMessageHandler(listen)
    try:
        for sheet in (stylesheet_for_theme(theme), keyed_window_stylesheet(theme, "medium")):
            assert sheet.count("{") == sheet.count("}")
            label = QLabel("x")
            qtbot.addWidget(label)
            label.setStyleSheet(sheet)
            label.ensurePolished()
    finally:
        qInstallMessageHandler(previous)
    assert not [message for message in warnings if "parse" in message.casefold()]
