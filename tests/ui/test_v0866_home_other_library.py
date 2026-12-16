"""A library question is never a side effect of opening Home."""

import threading

from PySide6.QtWidgets import QLabel, QPushButton
from tests.unit.test_v0866_data_folders import _database

from beatneat import data_folders as folders
from beatneat import platform_paths
from beatneat.application import other_library as other
from beatneat.ui.home_workspace import HomeWorkspace


def test_a_damaged_library_is_explained_only_once(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from beatneat.ui import folder_choice

    old, new = tmp_path / "old" / "v0", tmp_path / "new" / "v0"
    reason = "The library could not be read."
    problem = folders.FolderChoiceRequired(
        folders.FolderSummary(old, -1, "Unknown", reason),
        folders.FolderSummary(new, 1, "2026-01-02"),
    )
    messages = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: messages.append(box.text()))
    assert folder_choice.ask_desktop(problem)[0] is None
    (message,) = messages
    assert message.count(reason) == message.count(str(old)) == message.count(str(new)) == 1
    assert "delete" not in message.lower()


def test_ask_after_home_paints_keeps_the_current_library(qtbot, tmp_path, monkeypatch):
    old, new = tmp_path / "old" / "v0", tmp_path / "new" / "v0"
    _database(old, songs=2)
    _database(new)
    folders.choose_data_folder(old, new)
    from tests.unit.test_v0866_other_library import _add

    _add(new, 1)
    monkeypatch.setattr(platform_paths, "automatic_folders", lambda: (old, new))
    calls = []
    original = other.inspect_other

    def inspect(*args):
        calls.append(threading.get_ident())
        return original(*args)

    monkeypatch.setattr(other, "inspect_other", inspect)
    home = HomeWorkspace()
    qtbot.addWidget(home)
    assert not calls
    home.show()
    notice = home.findChild(QLabel, "homeOtherLibrary")
    ask = home.findChild(QPushButton, "homeAskNextStart")
    dismiss = home.findChild(QPushButton, "homeDismissOtherLibrary")
    qtbot.waitUntil(lambda: notice.isVisibleTo(home))
    assert "1 song" in notice.text() and str(new) in notice.text()
    assert all(b.accessibleName() and b.height() >= 24 for b in (ask, dismiss))
    home.hide()
    home.show()
    ask.click()
    qtbot.waitUntil(lambda: not notice.isVisibleTo(home))
    assert len(calls) == 1 and calls[0] != threading.get_ident()
    assert other.requested(old, new) and folders.choose_data_folder(old, new).path == old
