"""The loss of plays is always a separate, explicit preview choice."""

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox, QWidget


@pytest.mark.parametrize("answer", ["wait", "exclude", "write", "cancel"])
def test_wait_is_default_and_every_choice_has_a_name(qtbot, monkeypatch, answer, tmp_path: Path):
    from beatneat.ui.navidrome_tag_choice import ask_unread_moves

    parent = QWidget()
    qtbot.addWidget(parent)
    paths = [str(tmp_path / "<one>.mp3"), str(tmp_path / "Two.mp3")]

    def choose(box):
        assert box.textFormat() == Qt.TextFormat.PlainText
        assert "2 of 3" in box.text()
        assert all(path in box.detailedText() for path in paths)
        assert "Navidrome loses the plays" in box.informativeText()
        assert box.defaultButton().text() == "Wait"
        assert box.escapeButton().text() == "Cancel"
        buttons = {button.text(): button for button in box.buttons()}
        buttons[
            {
                "wait": "Wait",
                "exclude": "Leave these 2 out",
                "write": "Write now…",
                "cancel": "Cancel",
            }[answer]
        ].click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", choose)
    assert ask_unread_moves(parent, paths, 3) == answer


def test_a_single_song_does_not_offer_an_empty_preview(qtbot, monkeypatch, tmp_path: Path):
    from beatneat.ui.navidrome_tag_choice import ask_unread_moves

    parent = QWidget()
    qtbot.addWidget(parent)

    def close(box):
        assert not any(b.text().startswith("Leave") for b in box.buttons())
        return 0

    monkeypatch.setattr(QMessageBox, "exec", close)
    assert ask_unread_moves(parent, [str(tmp_path / "Song.mp3")], 1) == "cancel"
