"""0.9.12: Escape clears every search field in the same way, and Undo in a message works by key."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLineEdit,
    QMenu,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.history_buttons import HistoryButton
from beatneat.ui.messages_pages import CLEAR_SEARCH
from beatneat.ui.search_clear import enable_search_clear
from beatneat.ui.toast import CompletionMessage, ToastHost

UI = Path(__file__).resolve().parents[2] / "src" / "beatneat" / "ui"
KEY = Qt.Key
FIELD = re.compile(r"(?:self\.)?(\w*(?:search|find|filter)\w*)(?:: QLineEdit)? = QLineEdit\(")
# A list that opens over its choice box: Escape closes it, and what was typed goes with it.
WITHOUT = {("local_choices.py", "filter_edit")}


def test_every_search_field_is_cleared_with_escape() -> None:
    """A new search field joins the others: call ``enable_search_clear`` for it."""

    missing = [
        (path.name, field)
        for path in sorted(UI.rglob("*.py"))
        for text in [path.read_text("utf-8")]
        for field in FIELD.findall(text)
        if (path.name, field) not in WITHOUT
        and not re.search(rf"enable_search_clear\(\s*(?:self\.)?{field}\b", text)
    ]
    assert missing == []


@pytest.mark.parametrize("language", ["en", "de"])
def test_words_set_later_keep_the_key(qtbot: Any, language: str) -> None:
    with using_catalog(load_catalog(language)):
        box = QLineEdit()
        qtbot.addWidget(box)
        enable_search_clear(box)
        box.setToolTip("Titles, artists and albums.")
        assert box.toolTip() == f"Titles, artists and albums. {CLEAR_SEARCH()}"
        box.setToolTip(box.toolTip())
        assert box.toolTip().count(CLEAR_SEARCH()) == 1


def test_the_library_s_own_filters_are_cleared_too(qtbot: Any) -> None:
    from beatneat.ui.library_workspace import _track_text_facet

    dialog = QDialog()
    qtbot.addWidget(dialog)
    edit = _track_text_facet("genre", "Genre", "Only this genre.", 76)
    QVBoxLayout(dialog).addWidget(edit)
    width = edit.width()
    dialog.show()
    edit.setText("Folk")
    qtbot.keyClick(edit, KEY.Key_Escape)
    assert dialog.isVisible() and edit.text() == "" and CLEAR_SEARCH() in edit.toolTip()
    assert edit.width() == width and not edit.isClearButtonEnabled()  # as narrow as before
    qtbot.keyClick(edit, KEY.Key_Escape)
    assert not dialog.isVisible()


def test_a_column_menu_closes_with_the_second_escape(qtbot: Any) -> None:
    from beatneat.ui.local_choices import ColumnSearch

    menu = QMenu()
    qtbot.addWidget(menu)
    search = ColumnSearch(menu)
    menu.addAction("Album").setCheckable(True)
    menu.popup(menu.pos())
    qtbot.waitUntil(menu.isVisible)
    search.setText("tempo")
    qtbot.keyClick(search, KEY.Key_Escape)
    assert menu.isVisible() and search.text() == ""
    qtbot.keyClick(search, KEY.Key_Escape)
    assert not menu.isVisible()


class Window(QWidget):
    """Back, a page with a button and a list, and the messages over it."""

    def __init__(self) -> None:
        super().__init__()
        self.back = HistoryButton(forward=False)
        self.stack = QStackedWidget()
        self.page = QWidget()
        self.write = QPushButton("Write")
        self.table = QTableWidget(2, 2)
        line = QVBoxLayout(self.page)
        line.addWidget(self.write)
        line.addWidget(self.table)
        self.stack.addWidget(self.page)
        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        bar.addWidget(self.back)
        layout.addLayout(bar)
        layout.addWidget(self.stack)
        self.back.setEnabled(True)
        self.messages = ToastHost(self)
        self.resize(900, 600)


@pytest.fixture
def window(qtbot: Any) -> Window:
    window = Window()
    qtbot.addWidget(window)
    window.show()
    window.activateWindow()
    qtbot.waitExposed(window)
    return window


@pytest.mark.parametrize("key", [KEY.Key_Return, KEY.Key_Enter, KEY.Key_Space])
@pytest.mark.parametrize("before", ["write", "write turned off", "back", "nowhere"])
def test_undo_in_a_message_by_key_leaves_the_focus_on_the_page(
    qtbot: Any, window: Window, key: Qt.Key, before: str
) -> None:
    undone: list[QWidget | None] = []
    if before != "nowhere":
        place = window.back if before == "back" else window.write
        place.setFocus()
        qtbot.waitUntil(place.hasFocus)
    toast = window.messages.show_message(
        CompletionMessage("1 copy removed", undo=lambda: undone.append(QApplication.focusWidget()))
    )
    assert toast.undo_button is not None
    toast.undo_button.setFocus()
    qtbot.waitUntil(toast.undo_button.hasFocus)
    if before == "write turned off":
        window.write.setEnabled(False)

    qtbot.keyClick(toast.undo_button, key)

    # The question that follows gives the focus back to the same place.
    wanted = window.write if before == "write" else window.table
    assert undone == [wanted]
    assert QApplication.focusWidget() is wanted


def test_without_a_list_the_first_control_of_the_page_has_the_focus(
    qtbot: Any, window: Window
) -> None:
    window.table.hide()
    toast = window.messages.show_message(CompletionMessage("Wrote 3 tracks.", undo=lambda: None))
    toast.dismiss_button.setFocus()
    qtbot.waitUntil(toast.dismiss_button.hasFocus)
    qtbot.keyClick(toast.dismiss_button, KEY.Key_Escape)
    assert QApplication.focusWidget() is window.write


def test_a_message_that_goes_by_itself_moves_nothing(qtbot: Any, window: Window) -> None:
    window.write.setFocus()
    qtbot.waitUntil(window.write.hasFocus)
    toast = window.messages.show_message(CompletionMessage("Wrote 3 tracks.", undo=lambda: None))
    toast.dismiss()
    assert QApplication.focusWidget() is window.write
