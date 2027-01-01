from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton, QScrollArea, QVBoxLayout, QWidget

from beatneat.ui.toast import CompletionMessage, ToastHost
from beatneat.ui.write_confirmation import StructuredWriteDialog, WriteConfirmationSpec


def test_undo_with_enter_returns_to_the_control_that_had_focus(qtbot):
    parent = QWidget()
    qtbot.addWidget(parent)
    layout = QVBoxLayout(parent)
    layout.addWidget(QPushButton("Back"))
    action = QPushButton("Review")
    layout.addWidget(action)
    host = ToastHost(parent)
    parent.show()
    parent.activateWindow()
    action.setFocus()
    qtbot.waitUntil(action.hasFocus)
    calls = []
    toast = host.show_message(CompletionMessage("Done", undo=lambda: calls.append(1)))
    host.focus_newest()
    qtbot.keyClick(toast.undo_button, Qt.Key.Key_Return)
    assert calls == [1]
    assert action.hasFocus()


def test_question_scroll_has_a_name(qtbot):
    dialog = StructuredWriteDialog(WriteConfirmationSpec("Write", "Review", (), ()))
    qtbot.addWidget(dialog)
    scroll = dialog.findChild(QScrollArea, "writeConfirmationBodyScroll")
    assert scroll.accessibleName()
