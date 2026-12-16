"""0.8.x (unreleased), part U (U5): Activity's filter chips wrap instead of being squashed.

Part D noticed that at Large text in the minimum window width (1080 px) the Activity title row
squashed its filter chips below their words. The chips now keep their own width and wrap onto a
second line when the row is too narrow; with room they stay on one line, as before. A synthetic
database only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication

from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.theme import stylesheet_for_theme


@pytest.fixture
def session_factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def _activity(qtbot: Any, factory: SessionFactory, width: int, font_size: str) -> MainWindow:
    application = QApplication.instance()
    assert isinstance(application, QApplication)
    register_bundled_fonts()
    application.setStyleSheet(stylesheet_for_theme("midnight", font_size))
    window = MainWindow(factory, user_settings=UserSettings(font_size=font_size))
    qtbot.addWidget(window)
    window.resize(width, 800)
    window.show()
    qtbot.waitExposed(window)
    window.navigation_controller.go_to_workspace(Workspace.ACTIVITY)
    for _ in range(3):
        QApplication.processEvents()
        qtbot.wait(30)
    return window


@pytest.mark.parametrize(
    ("width", "font_size"), [(1024, "large"), (1024, "medium"), (1366, "large"), (1920, "medium")]
)
def test_the_chips_keep_their_words_and_wrap_when_the_row_is_narrow(
    qtbot: Any, session_factory: SessionFactory, width: int, font_size: str
) -> None:
    window = _activity(qtbot, session_factory, width, font_size)
    chips = window.activity_workspace.filters
    buttons = list(chips.buttons.values())
    for button in buttons:
        assert button.isVisible()
        # Never squashed below its words.
        assert button.width() >= button.sizeHint().width(), button.text()
        assert chips.rect().contains(button.geometry()), button.text()
    lines = {button.mapTo(chips, QPoint(0, 0)).y() for button in buttons}
    one_line = sum(button.sizeHint().width() for button in buttons) + 6 * (len(buttons) - 1)
    if chips.width() >= one_line:
        assert len(lines) == 1  # with room, one line as before
    else:
        assert len(lines) >= 2
    window.close()
