"""A refusal can request a new question, never a second attempt at the move."""

from __future__ import annotations

from threading import Event

import pytest
from PySide6.QtCore import Qt
from tests.unit.application.test_v0867_data_move import DB
from tests.unit.application.test_v0867_data_move import pair as pair

from beatneat.application import data_move as move
from beatneat.application import data_move_start as start
from beatneat.ui import data_move as ui


def _show(pair, qtbot):
    start.request(*pair)
    dialog = ui.MoveDialog(start.pending(*pair))
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: not dialog._runner.busy, timeout=15000)
    return dialog


def _busy(*args, **kwargs):
    raise move._busy(None)


@pytest.mark.parametrize("back", [False, True])
@pytest.mark.parametrize("choice", ["retry", "enter", "escape", "close"])
def test_only_explicit_retry_keeps_the_same_question(pair, qtbot, monkeypatch, back, choice):
    old, new = pair
    if back:
        move.execute(move.preview(old, new))
    monkeypatch.setattr(move, "preview", _busy)
    dialog = _show(pair, qtbot)
    item = start.pending(*pair)
    assert dialog.retry.isVisible() and not dialog.retry.isDefault()
    assert dialog.retry.accessibleName() == dialog.retry.text()
    assert dialog.later.accessibleName() == "Not now" and dialog.later.hasFocus()
    if choice == "retry":
        dialog.retry.click()
    elif choice == "close":
        dialog.close()
    else:
        qtbot.keyClick(dialog, Qt.Key.Key_Escape if choice == "escape" else Qt.Key.Key_Return)
    assert not dialog.isVisible()
    start.arm(old, new, item.source, guide_waits=lambda: False)
    assert start.pending(*pair) == (item if choice == "retry" else None)
    assert start.available(*pair) == item
    assert (item.source / DB).is_file()
    start.request(*pair)
    assert start.pending(*pair) == item


@pytest.mark.parametrize("phase", ["estimate", "move"])
@pytest.mark.parametrize("retry", [True, False])
def test_late_refusal_can_ask_again_without_repeating_the_move(
    pair, qtbot, monkeypatch, phase, retry
):
    old, new = pair
    monkeypatch.setattr(ui, "starters", lambda: ())
    dialog = _show(pair, qtbot)
    item = start.pending(*pair)
    if phase == "estimate":
        monkeypatch.setattr(ui.QFileDialog, "getExistingDirectory", lambda *_: str(old.parent))
        monkeypatch.setattr(ui, "estimate", _busy)
        dialog.backup.click()
    else:
        monkeypatch.setattr(move, "execute", _busy)
        dialog.action.click()
    qtbot.waitUntil(lambda: not dialog._runner.busy, timeout=15000)
    assert dialog.retry.isVisible() and dialog.later.text() == "Not now"
    assert not dialog.action.isVisible() and not dialog.backup.isVisible()
    if phase == "move":
        assert start.pending(*pair) is None
    (dialog.retry if retry else dialog.later).click()
    assert not dialog.isVisible()
    assert start.pending(*pair) == (item if retry else None)
    assert (old / DB).is_file() and not new.exists()


def test_retry_never_switches_to_the_opposite_direction(pair, qtbot, monkeypatch):
    old, new = pair
    with monkeypatch.context() as patch:
        patch.setattr(move, "preview", _busy)
        dialog = _show(pair, qtbot)
    start.dismiss(start.pending(*pair))
    move.execute(move.preview(*pair))
    assert start.available(*pair).back
    dialog.retry.click()
    assert dialog.isVisible() and "changed" in dialog.status.text()
    assert start.pending(*pair) is None and old.is_file() and (new / DB).is_file()


def test_refusal_after_later_while_checking_honours_the_click(pair, qtbot, monkeypatch):
    gate = Event()

    def refuse(*args):
        assert gate.wait(5)
        _busy()

    monkeypatch.setattr(move, "preview", refuse)
    start.request(*pair)
    dialog = ui.MoveDialog(start.pending(*pair))
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.later.click()
    gate.set()
    qtbot.waitUntil(lambda: not dialog._runner.busy, timeout=15000)
    assert not dialog.isVisible() and start.pending(*pair) is None


def test_a_failed_dismissal_says_why_and_still_lets_the_desktop_open(pair, qtbot, monkeypatch):
    def full(_):
        raise move.TemporaryMoveError("The drive needs more free space.")

    monkeypatch.setattr(move, "preview", _busy)
    dialog = _show(pair, qtbot)
    monkeypatch.setattr(start, "dismiss", full)
    dialog.later.click()
    assert dialog.isVisible() and "space" in dialog.details.toPlainText()
    assert "again" in dialog.status.text() and dialog.later.text() == "Close"
    dialog.later.click()
    assert not dialog.isVisible() and start.pending(*pair)


@pytest.mark.parametrize("problem", ["linked parent", "unclean close"])
def test_preview_classifies_the_folder_without_moving_or_repairing_it(
    pair, qtbot, monkeypatch, problem
):
    old, new = pair
    sidecar = old / (DB + "-journal")
    if problem == "linked parent":
        junction = type(old).is_junction
        monkeypatch.setattr(type(old), "is_junction", lambda p: p == old.parent or junction(p))
    else:
        sidecar.write_bytes(b"interrupted")
    dialog = _show(pair, qtbot)
    retry = problem == "unclean close"
    assert dialog.later.text() == ("Not now" if retry else "Close")
    assert dialog.retry.isVisible() == retry
    assert dialog.later.isDefault() and "clears this request" in dialog.status.text()
    dialog.close()
    start.arm(old, new, old, guide_waits=lambda: False)
    assert not start.pending(*pair)
    assert (old / DB).is_file() and not new.exists()
    if retry:
        assert sidecar.read_bytes() == b"interrupted"


def test_automatic_deferral_waits_for_the_guide_without_an_error(pair, qtbot, monkeypatch):
    def defer(*args):
        raise move.DeferMove("Finish the guide first.")

    monkeypatch.setattr(move, "preview", defer)
    dialog = _show(pair, qtbot)
    assert not dialog.isVisible() and start.pending(*pair)
