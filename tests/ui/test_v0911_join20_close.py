"""A queued confirmation can arrive in a child dialog during accepted Close."""

import pytest
from PySide6.QtWidgets import QMessageBox, QWidget

from beatneat.ui.write_confirmation import WriteConfirmationSpec, confirm_write


@pytest.mark.parametrize("closing", [False, True])
def test_confirm_write_obeys_the_owning_window(qtbot, monkeypatch, closing):
    window = QWidget()
    qtbot.addWidget(window)
    panel = QWidget(window)
    window._close_committed = closing
    questions = []

    def yes(*args, **kwargs):
        questions.append(args)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", yes)
    spec = WriteConfirmationSpec("Save", "Save the title", (), ())
    assert confirm_write(panel, spec) is not closing
    assert len(questions) == int(not closing)
