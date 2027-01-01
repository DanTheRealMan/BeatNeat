from PySide6.QtCore import Qt

from beatneat.ui.playlist_picker import PlaylistPicker


def test_escape_clears_a_search_and_announces_the_key(qtbot):
    picker = PlaylistPicker()
    qtbot.addWidget(picker)
    picker.search.setText("Example")
    qtbot.keyClick(picker.search, Qt.Key.Key_Escape)
    assert picker.search.text() == ""
    assert "Esc" in picker.search.accessibleDescription()


def test_only_clear_editable_searches_and_leave_empty_escape_for_the_dialog(qtbot):
    from PySide6.QtWidgets import QDialog, QLineEdit, QVBoxLayout

    from beatneat.ui.search_clear import enable_search_clear

    dialog = QDialog()
    qtbot.addWidget(dialog)
    box = QLineEdit("Blue")
    QVBoxLayout(dialog).addWidget(box)
    enable_search_clear(box)
    dialog.show()
    qtbot.keyClick(box, Qt.Key.Key_Escape)
    assert dialog.isVisible() and not box.text()
    qtbot.keyClick(box, Qt.Key.Key_Escape)
    assert not dialog.isVisible()
    box.setText("Keep")
    box.setReadOnly(True)
    qtbot.keyClick(box, Qt.Key.Key_Escape)
    assert box.text() == "Keep"
