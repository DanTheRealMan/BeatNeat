"""0.9.12: what a walk through the finished program found. A page built ahead lay over Tools, a
click did not reach the first field of a page, and sentences about Undo said less than they knew."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLineEdit, QStackedWidget, QWidget
from tests.ui.test_v0833b_responsive_shell import _window

from beatneat.ui import measuring_page
from beatneat.ui import review_messages as msg
from beatneat.ui.focus_order import place_in_tab_order
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.program_undo import jriver_copy_question
from beatneat.ui.sound_steps import SoundSteps


def test_a_workshop_never_lies_over_the_tools(qtbot: Any, tmp_path: Any) -> None:
    window = _window(qtbot, tmp_path)
    window.lazy_pages.ensure(Workspace.TOOLS)
    assert window.tools_workspace._sound_workshop is None
    window.show()
    window.navigation.setCurrentRow(Workspace.TOOLS)
    QApplication.processEvents()

    pages = window.tools_workspace.pages
    assert window.tools_workspace._sound_steps_page is None
    window.tools_wiring.open_tool("sound_workshop")
    page = window.tools_workspace._sound_steps_page
    assert page.isVisible() and pages.currentWidget() is page
    window.tools_workspace.show_list()
    QApplication.processEvents()
    assert pages.isVisible() and not page.isVisible()
    for x, y in ((20, 20), (pages.width() // 4, pages.height() // 3)):
        found = pages.childAt(x, y)
        assert found is None or not (found is page or page.isAncestorOf(found))

    window.tools_wiring.open_tool("sound_workshop")
    assert page.isVisible() and pages.currentWidget() is page


def test_tab_order_preserves_every_policy_in_a_focus_proxy_chain(qtbot: Any) -> None:
    shell = QWidget()
    qtbot.addWidget(shell)
    page, middle, field, after = QWidget(shell), QWidget(shell), QLineEdit(shell), QLineEdit(shell)
    page.setFocusProxy(middle)
    middle.setFocusProxy(field)
    middle.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
    field.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    place_in_tab_order(after, page)

    assert page.focusProxy() is middle and middle.focusProxy() is field
    assert page.focusPolicy() == Qt.FocusPolicy.NoFocus
    assert middle.focusPolicy() == Qt.FocusPolicy.ClickFocus
    assert field.focusPolicy() == Qt.FocusPolicy.StrongFocus


def test_a_click_still_gives_the_first_field_of_a_page_the_keyboard(qtbot: Any) -> None:
    """``setTabOrder`` is given the field as the page's focus proxy for a moment. Qt hands a
    focus policy on to the proxy: the field kept "only with Tab"."""

    shell, stack = QWidget(), QStackedWidget()
    before, page, field = QLineEdit(), QWidget(), QLineEdit()
    QHBoxLayout(page).addWidget(field)
    row = QHBoxLayout(shell)
    row.addWidget(before)
    row.addWidget(stack)
    stack.addWidget(page)
    qtbot.addWidget(shell)
    shell.show()
    usual = field.focusPolicy()

    place_in_tab_order(page, before)

    assert field.focusPolicy() == usual == Qt.FocusPolicy.StrongFocus
    assert page.focusPolicy() == Qt.FocusPolicy.NoFocus and page.focusProxy() is None
    before.setFocus()
    qtbot.mouseClick(field, Qt.MouseButton.LeftButton)
    assert shell.focusWidget() is field


def test_find_a_tool_takes_the_letters_after_a_click(qtbot: Any, tmp_path: Any) -> None:
    window = _window(qtbot, tmp_path)
    window.show()
    window.navigation.setCurrentRow(Workspace.TOOLS)
    QApplication.processEvents()
    field = window.tools_workspace.list_page.finder
    assert isinstance(field, QLineEdit)
    qtbot.mouseClick(field, Qt.MouseButton.LeftButton)
    assert QApplication.focusWidget() is field
    qtbot.keyClicks(QApplication.focusWidget(), "a")
    assert field.text() == "a" and window.navigation.currentRow() == Workspace.TOOLS


def test_a_replaced_original_is_not_called_untouched() -> None:
    """A format of its own gives a replaced song a new name too."""

    song = SimpleNamespace(path="R:\\Music\\Song.mp3", target="R:\\Music\\Song.m4a")
    page = SimpleNamespace(_replaced={song.path: True})
    assert SoundSteps._undo_words(page, song) == msg.SOUND_ASK_UNDO_REPLACE()
    page._replaced = {song.path: False}
    assert SoundSteps._undo_words(page, song) == msg.SOUND_ASK_UNDO_COPIES()
    page._replaced = {}
    assert SoundSteps._undo_words(page, song) == msg.SOUND_ASK_UNDO_COPIES()
    same = SimpleNamespace(path=song.path, target=song.path)
    assert SoundSteps._undo_words(page, same) == msg.SOUND_ASK_UNDO_REPLACE()


def test_a_refused_undo_names_each_song_with_its_reason() -> None:
    assert measuring_page.undo_left_words({"R:\\Music\\A.mp3": "It changed since."}) == (
        "1 file stays as it is: It changed since."
    )
    two = {"R:\\Music\\A.mp3": "It changed since.", "R:\\Music\\B.mp3": "It is gone."}
    assert measuring_page.undo_left_words(two) == (
        "2 files stay as they are. A.mp3: It changed since. B.mp3: It is gone."
    )
    many = {f"R:\\Music\\{n}.mp3": "It changed since." for n in range(8)}
    said = measuring_page.undo_left_words(many)
    assert said.startswith("8 files stay as they are. 0.mp3: ") and said.endswith(" and 3 more")
    assert "4.mp3" in said and "5.mp3" not in said


def test_undo_of_a_copy_to_jriver_is_no_repair() -> None:
    question = jriver_copy_question("Evening mix")
    assert question.confirm_label == question.title == msg.JRIVER_COPY_UNDO()
    assert "repair" not in question.confirm_label.casefold()
