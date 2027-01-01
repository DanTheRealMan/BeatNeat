"""Once the window closes, no question of it counts, whichever window or tool asks it."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QDialog, QMessageBox, QVBoxLayout, QWidget

from beatneat.ui import tool_run, write_confirmation
from beatneat.ui.activity_wiring import ask_batch_undo_repairs
from beatneat.ui.folder_art_panel import FolderArtworkPanel
from beatneat.ui.notices import show_notice
from beatneat.ui.playlist_file_confirmation import choose_playlist_removal
from beatneat.ui.sidecar_settlement_dialog import SidecarSettlementDialog, ask_sidecar_choice
from beatneat.ui.write_confirmation import (
    StructuredWriteDialog,
    WriteConfirmationSpec,
    confirm_cover_choices,
    confirm_cover_picks,
    confirm_write,
)
from beatneat.ui.write_dialog import WriteConfirmationDialog, WriteDialogSpec

_YES = QMessageBox.StandardButton.Yes
_SPEC = WriteConfirmationSpec("Save", "Save the covers", (), ())
_OLD_SPEC = WriteDialogSpec(
    title="Remove",
    operation="Remove the copies",
    scope="One copy",
    changes=(),
    unchanged=(),
    sequence=(),
    reversibility="No Undo",
    confirm_label="Remove",
)


@pytest.fixture
def place(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    window._close_committed = False
    return SimpleNamespace(window=window, panel=QWidget(window))


def _notice(panel):
    return show_notice("question", panel, "Save", "Save it?", _YES, _YES) == _YES


_ADAPTED = {
    "write": lambda panel: confirm_write(panel, _SPEC),
    "covers": lambda panel: confirm_cover_choices(panel, _SPEC) is not None,
    "cover picks": lambda panel: confirm_cover_picks(panel, _SPEC) is not None,
    "older write": lambda panel: WriteConfirmationDialog.confirm(panel, _OLD_SPEC),
    "notice": _notice,
    "tool": lambda panel: tool_run._ask(panel, "Save", "Save it?"),
}


@pytest.mark.parametrize("closes", ["no", "before", "while it is open"])
@pytest.mark.parametrize("name", _ADAPTED)
def test_a_yes_counts_only_while_the_window_stays(place, monkeypatch, name, closes):
    place.window._close_committed = closes == "before"
    asked = []

    def yes(*args, **kwargs):
        asked.append(True)
        place.window._close_committed = closes != "no"
        return _YES

    monkeypatch.setattr(QMessageBox, "question", yes)
    assert _ADAPTED[name](place.panel) is (closes == "no")
    assert len(asked) == int(closes != "before")


def _folder_art(panel):
    dialog = QDialog(panel)
    return FolderArtworkPanel._ask(dialog, QVBoxLayout(dialog), "Save", "Save")


def _sidecar(panel):
    preview = {"path": "C:/Music/Album/cover.jpg"}
    return ask_sidecar_choice(panel, preview) is not None


_DIALOGS = {
    "write": lambda panel: confirm_write(panel, _SPEC),
    "covers": lambda panel: confirm_cover_choices(panel, _SPEC) is not None,
    "cover picks": lambda panel: confirm_cover_picks(panel, _SPEC) is not None,
    "older write": lambda panel: WriteConfirmationDialog.confirm(panel, _OLD_SPEC),
    "folder art": _folder_art,
    "sidecar": _sidecar,
}


@pytest.mark.parametrize("closes", ["no", "before", "while it is open"])
@pytest.mark.parametrize("name", _DIALOGS)
def test_a_dialog_is_accepted_only_while_the_window_stays(place, monkeypatch, name, closes):
    place.window._close_committed = closes == "before"
    shown = []

    def accept(self):
        shown.append(self)
        self.choice = "keep"
        place.window._close_committed = closes != "no"
        return QDialog.DialogCode.Accepted

    def plain(self, parent, preview):
        QDialog.__init__(self, parent)

    monkeypatch.setattr(SidecarSettlementDialog, "__init__", plain)
    for kind in (QDialog, StructuredWriteDialog, WriteConfirmationDialog, SidecarSettlementDialog):
        monkeypatch.setattr(kind, "exec", accept)
    assert write_confirmation.QMessageBox.question is write_confirmation._ORIGINAL_QUESTION
    assert _DIALOGS[name](place.panel) is (closes == "no")
    assert len(shown) == int(closes != "before")


def _box(panel):
    box = show_notice("box", panel)
    box.setStandardButtons(_YES | QMessageBox.StandardButton.No)
    return box.exec() == _YES


_BOXES = {
    "undo repairs": lambda panel: ask_batch_undo_repairs(panel, "One repair.") is not None,
    "playlists": lambda panel: choose_playlist_removal(panel, ["C:/Music/Song.mp3"]) is not None,
    "box": _box,
    "notice": _notice,
}


@pytest.mark.parametrize("closes", ["no", "before", "while it is open"])
@pytest.mark.parametrize("name", _BOXES)
def test_a_button_counts_only_while_the_window_stays(place, monkeypatch, name, closes):
    place.window._close_committed = closes == "before"
    pressed = []

    def press(self):
        choice = next(
            button
            for button in self.buttons()
            if self.buttonRole(button) != QMessageBox.ButtonRole.RejectRole
            and not button.text().startswith("Show Details")
        )
        choice.click()
        pressed.append(choice.text())
        place.window._close_committed = closes != "no"
        return self.standardButton(choice).value

    monkeypatch.setattr(QMessageBox, "exec", press)
    assert _BOXES[name](place.panel) is (closes == "no")
    assert len(pressed) == int(closes != "before")


def test_what_closing_itself_says_is_still_shown(place, monkeypatch):
    place.window._close_committed = True
    shown = []
    monkeypatch.setattr(QMessageBox, "exec", lambda self: shown.append(self.text()))
    show_notice("information", place.window, "BeatNeat", "Two covers wait.")
    assert shown == ["Two covers wait."]
