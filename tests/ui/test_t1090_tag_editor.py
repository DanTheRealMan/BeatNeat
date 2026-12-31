"""Enable the tag editor in place, then make each queued action unambiguous."""

from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox
from tests.ui.test_t1090_library import library as library
from tests.ui.test_tag_editor_dialog import _Service

from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.db.writer_lease import WriterLeaseUnavailableError
from beatneat.ui import tag_editor_dialog
from beatneat.ui.navigation_map import Workspace


@pytest.mark.parametrize("answer", ["yes", "no", "refused", "selection", "safe"])
def test_disabled_editor_offers_to_enable_in_place(library, monkeypatch, answer: str) -> None:
    window = library
    page = window.library_page
    table = page.inventory_table
    assert not window._user_settings.tag_editor_enabled
    selected = window.library_actions_controller.tag_editor_track_source()()
    draft = window.settings_controls.backup_directory_setting
    draft.setText("Pending change")
    editor = Mock()
    monkeypatch.setattr(tag_editor_dialog, "TagEditorDialog", editor)
    asked = []

    def ask(_window, _title, prompt, _buttons, default):
        asked.append((prompt, default))
        if answer == "selection":
            table.selectRow(1)
        if answer == "safe":
            window._safe_mode = True
        return QMessageBox.StandardButton.No if answer == "no" else QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", ask)
    if answer == "refused":
        monkeypatch.setattr(
            window.settings_form,
            "save_setting_changes",
            Mock(side_effect=WriterLeaseUnavailableError),
        )
    page.open_tag_editor()
    assert asked == [
        (
            "The tag editor is off. Turn it on?\n\n"
            "It lets you change tags by hand. Each change keeps a backup, and Undo takes it back.",
            QMessageBox.StandardButton.No,
        )
    ]
    assert window.navigation.currentRow() == Workspace.LIBRARY
    if answer != "selection":
        assert window.library_actions_controller.tag_editor_track_source()() == selected
    assert window._user_settings.tag_editor_enabled is (answer == "yes")
    with window._session_factory() as session:
        saved = UserSettingsRepository(session).read()
    assert saved.tag_editor_enabled is (answer == "yes")
    assert str(saved.backup_directory) != "Pending change"
    assert draft.text() == "Pending change"
    assert window.settings_form.settings_from_controls().tag_editor_enabled is (answer == "yes")
    if answer == "yes":
        assert editor.call_args.args[0] == selected
        editor.return_value.exec.assert_called_once()
    else:
        editor.assert_not_called()


def test_add_action_hint_and_clear_only_on_success(qtbot: Any) -> None:
    service = _Service()
    dialog = tag_editor_dialog.TagEditorDialog(((3, Path("clip.mp3")),), lambda: service)
    qtbot.addWidget(dialog)
    dialog.show()
    assert not dialog.action_hint.isVisible()
    dialog.more.click()
    assert dialog.action_hint.isVisible()
    assert dialog.action_hint.text() == "Add actions to run after the changes above."
    assert dialog.add_action.accessibleDescription() == dialog.action_hint.text()
    assert not dialog.preview.isEnabled()
    dialog.action.setCurrentIndex(dialog.action.findData("replace"))
    dialog.replacement.setPlainText("After")
    dialog.add_action.click()
    assert not dialog._actions
    assert dialog.replacement.toPlainText() == "After"
    dialog.argument.setPlainText("Before")
    dialog.add_action.setFocus()
    qtbot.keyClick(dialog.add_action, Qt.Key.Key_Space)
    assert dialog.preview.isEnabled()
    assert dialog._actions[0].find == "Before"
    assert dialog._actions[0].replacement == "After"
    dialog.field.setCurrentIndex(dialog.field.findData("album"))
    assert dialog.argument.toPlainText() == dialog.replacement.toPlainText() == ""
    dialog.names_button.click()
    assert not dialog.action_hint.isVisible()


@pytest.mark.parametrize(
    ("field", "bad", "good"),
    [
        ("date", "20o8", "2009"),
        ("date", "2009-02-29", "2008-02-29"),
        ("track_number", "2a", "2"),
        ("disc_total", "0", "3"),
    ],
)
def test_edit_marks_bad_value_at_once_and_clears_on_correction(qtbot, field, bad, good):
    dialog = tag_editor_dialog.TagEditorDialog(((3, Path("clip.mp3")),), _Service)
    qtbot.addWidget(dialog, before_close_func=lambda d: d.form.load({}))
    dialog.show()
    edit = dialog.form.inputs[field]
    edit.setText(bad)
    assert edit.accessibleDescription() and not dialog.preview.isEnabled()
    assert dialog.form.errors[field].isVisible()
    assert dialog.form.errors[field].text() == edit.accessibleDescription()
    edit.setText(good)
    assert dialog.preview.isEnabled() and not edit.accessibleDescription()
    assert not dialog.form.errors[field].isVisible()
    assert not dialog.status.text()
