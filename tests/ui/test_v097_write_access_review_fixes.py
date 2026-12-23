"""0.9.7, part W review fixes: the question at the click never acts on the wrong thing, never
drops an action silently, and controls blocked only by read-only stay clickable.

* The action that continues after a switch runs only on what was clicked: when the selection
  changed while the window took over writing, or the dialog clicked in has closed, nothing runs
  and the window says to click again.
* A second click during a take-over says that only the last click continues; a click while
  "Check the server" runs asks once that check has answered.
* A Give writing back whose server start fails while the window closes records the failure
  for the next start; one that ends as the window stopped writing says so.
* A track-menu item, an Activity Undo or a dialog button blocked only because this window is
  read-only stays enabled; its click asks. Any other reason still disables it.

Everything is synthetic: the 0.7.80 harness (temporary database, fake lease, fake server
transport) and fake dialogs that record the question and answer it.
"""

from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QPushButton, QWidget
from tests.ui.test_v0775_writer_takeover_window import (
    SERVER,
    _flush,
    _idle,
    _no_confirmation,
    _publish,
)
from tests.ui.test_v097_give_writing_back import _Setup, setup  # noqa: F401
from tests.ui.test_v097_write_access_question import _read_only

from beatneat.automation.server_restart import RestartResult, failure_file
from beatneat.ui.action_availability import (
    ReadOnlyReason,
    ask_at_click,
    report_blocker,
    set_action_blocker,
)
from beatneat.ui.desktop_writer import DesktopWriter
from beatneat.ui.track_context_menu import (
    TrackGroup,
    TrackMenuItem,
    TrackMenuSpec,
    build_track_menu,
    menu_action,
)
from beatneat.ui.write_access_question import SameClick
from beatneat.ui.writer_handover import WaitingServerFound

_WAIT_MS = 10_000


def _switch(qtbot: Any, window: Any, threads: Any) -> None:
    """The status read, the box (answered by the fake), the take-over, startup recovery."""

    _idle(qtbot, window)
    _idle(qtbot, window)
    qtbot.waitUntil(lambda: bool(threads.targets), timeout=_WAIT_MS)
    threads.targets[0]()
    qtbot.waitUntil(lambda: window.database_writer_state == "ready", timeout=_WAIT_MS)
    _flush(qtbot)


def _taking_over(qtbot: Any, controller: Any, questions: Any) -> None:
    """The status read has answered, the box was answered, and the take-over runs."""

    from beatneat.ui import writer_lease_controller as module

    qtbot.waitUntil(lambda: bool(questions.asked), timeout=_WAIT_MS)
    runner = controller._writer_takeover_runner
    qtbot.waitUntil(lambda: runner.busy and runner.phase == module._TAKEOVER_RUN, timeout=_WAIT_MS)


# -- 1. only on what was clicked ----------------------------------------------------------------


def test_a_selection_changed_during_the_switch_runs_nothing(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, _writer, _lease, threads, transport, _questions = _read_only(
        qtbot, tmp_path, answer="yes"
    )
    _publish(tmp_path)
    _no_confirmation(monkeypatch)
    transport.release.set()
    selection = ["Synthetic Row A"]
    ran: list[str] = []
    retry = SameClick(lambda: ran.append(selection[0]), lambda: tuple(selection), "Keep as is")

    window.writer_lease_controller.ask_to_write("decide", retry=retry)
    selection[0] = "Synthetic Row B"  # the user moved on while the take-over ran
    _switch(qtbot, window, threads)

    assert ran == [], "row B was never confirmed"
    text = window.status_label.text()
    assert "what you clicked changed" in text and "click Keep as is again" in text


def test_the_same_selection_runs_once(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, _writer, _lease, threads, transport, _questions = _read_only(
        qtbot, tmp_path, answer="yes"
    )
    _publish(tmp_path)
    _no_confirmation(monkeypatch)
    transport.release.set()
    ran: list[str] = []
    retry = SameClick(lambda: ran.append("A"), lambda: ("Synthetic Row A",), "Keep as is")

    window.writer_lease_controller.ask_to_write("decide", retry=retry)
    _switch(qtbot, window, threads)

    qtbot.waitUntil(lambda: ran == ["A"], timeout=_WAIT_MS)


class _Pairs(QDialog):
    """A dialog whose own button asked (as Forget in the saved pairs)."""

    def __init__(self) -> None:
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.forgotten: list[str] = []

    def forget(self) -> None:
        self.forgotten.append("pair")


def test_a_dialog_closed_during_the_switch_is_not_called(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, _writer, _lease, threads, transport, _questions = _read_only(
        qtbot, tmp_path, answer="yes"
    )
    _publish(tmp_path)
    _no_confirmation(monkeypatch)
    transport.release.set()
    dialog = _Pairs()
    dialog.show()
    seen = dialog.forgotten

    window.writer_lease_controller.ask_to_write("forget this pair", retry=dialog.forget)
    dialog.close()  # deleted later (WA_DeleteOnClose)
    _switch(qtbot, window, threads)

    assert seen == []
    assert "has closed" in window.status_label.text()


# -- 4. never dropped silently ------------------------------------------------------------------


def test_a_second_click_during_a_take_over_says_only_the_last_continues(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, _writer, _lease, threads, transport, questions = _read_only(
        qtbot, tmp_path, answer="yes"
    )
    _publish(tmp_path)
    _no_confirmation(monkeypatch)
    ran: list[str] = []
    controller = window.writer_lease_controller
    controller.ask_to_write("approve", retry=lambda: ran.append("approve"))
    _taking_over(qtbot, controller, questions)

    controller.ask_to_write("withdraw the approval", retry=lambda: ran.append("withdraw"))

    text = window.status_label.text()
    assert "only your last click continues" in text and "approve does not" in text
    dialog = controller._writer_takeover_dialog
    assert dialog is not None and "withdraw the approval" in dialog.then_label.text()
    assert len(questions.asked) == 1, "the second click joins the take-over"
    transport.release.set()
    _idle(qtbot, window)
    threads.targets[0]()
    qtbot.waitUntil(lambda: ran == ["withdraw"], timeout=_WAIT_MS)


def test_a_click_while_check_the_server_runs_asks_once_it_has_answered(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui import writer_lease_controller as module

    window, _writer, _lease, threads, transport, questions = _read_only(
        qtbot, tmp_path, answer="yes"
    )
    _publish(tmp_path)
    _no_confirmation(monkeypatch)
    controller = window.writer_lease_controller
    transport.status_open.clear()  # "Check the server" waits for its answer
    assert controller._start_writer_check(SERVER, phase=module._MANUAL_CHECK)
    ran: list[str] = []

    controller.ask_to_write("approve", retry=lambda: ran.append("approve"))

    assert questions.asked == []
    assert "the question opens once it has answered" in window.status_label.text()
    transport.status_open.set()
    transport.release.set()
    _switch(qtbot, window, threads)
    assert len(questions.asked) == 1
    qtbot.waitUntil(lambda: ran == ["approve"], timeout=_WAIT_MS)


def test_a_take_over_that_ends_read_only_says_the_action_did_not_start(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, writer, _lease, _threads, transport, questions = _read_only(
        qtbot, tmp_path, answer="yes"
    )
    _publish(tmp_path)
    _no_confirmation(monkeypatch)
    controller = window.writer_lease_controller
    controller.ask_to_write("approve", retry=lambda: None)
    _taking_over(qtbot, controller, questions)

    controller.stop_writer_takeover()
    transport.release.set()
    _idle(qtbot, window)
    _flush(qtbot)

    assert writer.state == "read_only"
    assert "approve did not start" in window.status_label.text()


# -- 3. Give writing back and the close ---------------------------------------------------------


def test_a_give_back_start_that_fails_while_closing_is_recorded(
    setup: _Setup,  # noqa: F811
    qtbot: Any,
) -> None:
    window = setup.window
    controller = window.writer_lease_controller
    setup.starts.result = RestartResult(False, reason="it exited at once (code 1).")
    gate = threading.Event()
    setup.starts.gate = gate
    data_dir = controller._data_dir()
    assert data_dir is not None

    controller.give_writing_back()
    assert setup.starts.entered.wait(10), "the give-back's worker is in the start"
    window.close()
    gate.set()
    assert controller.wait_for_server_restart(10)

    assert len(setup.starts.calls) == 1, "the close did not start it a second time"
    assert failure_file(data_dir).exists(), "the next start says the server did not start"


def test_a_give_back_that_ends_as_the_window_stopped_writing_says_so(
    setup: _Setup,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = setup.window
    controller = window.writer_lease_controller
    seen: list[str] = []
    monkeypatch.setattr(
        controller,
        "show_writer_takeover_notice",
        lambda title, _message, **_options: seen.append(title),
    )
    # This window stopped writing just as the server answered (startup recovery, say).
    monkeypatch.setattr(DesktopWriter, "state", property(lambda _writer: "recovering"))
    found = WaitingServerFound(4242, "http://127.0.0.1:1/", client=SimpleNamespace())  # type: ignore[arg-type]

    controller._on_give_back_found("give_back", found)

    assert seen == ["Give writing back stopped"]
    assert "nothing was handed over" in window.status_label.text()


# -- 6. clickable while only read-only ----------------------------------------------------------


def _item(asked: list[str], ran: list[str]) -> TrackMenuItem:
    return TrackMenuItem(
        key="synthetic_write",
        group=TrackGroup.FILES,
        text="Write synthetic tags",
        trigger=lambda: ran.append("ran"),
        changes="files",
    )


def test_a_menu_item_blocked_only_by_read_only_stays_enabled_and_asks(qtbot: Any) -> None:
    parent = QWidget()
    qtbot.addWidget(parent)
    asked: list[str] = []
    ran: list[str] = []
    spec = TrackMenuSpec("library", 1, [_item(asked, ran)])

    def ask(action: str) -> bool:
        asked.append(action)
        return True

    reason = ReadOnlyReason("Read-only: another program writes.", "change files")
    menu = build_track_menu(spec, parent, blocker=lambda _changes: reason, ask=ask)
    action = menu_action(menu, "synthetic_write")
    assert action is not None and action.isEnabled()
    assert action.toolTip() == reason
    action.trigger()
    assert asked == ["change files"] and ran == []

    other = build_track_menu(spec, parent, blocker=lambda _changes: "Safe Mode is on.", ask=ask)
    blocked = menu_action(other, "synthetic_write")
    assert blocked is not None and not blocked.isEnabled(), "any other reason still disables"


def test_controls_blocked_only_by_read_only_stay_enabled_and_their_click_asks(
    qtbot: Any,
) -> None:
    asked: list[str] = []
    reason = ReadOnlyReason("Read-only.", "undo this change", lambda: asked.append("asked"))
    button = QPushButton("Undo")
    qtbot.addWidget(button)

    set_action_blocker(button, reason)
    assert button.isEnabled() and button.toolTip() == "Read-only."
    shown: list[str] = []
    assert report_blocker(reason, shown.append)
    assert shown == ["Read-only."] and asked == ["asked"]

    set_action_blocker(button, "A job is running.")
    assert not button.isEnabled()
    assert ask_at_click("A job is running.") == "A job is running."
    assert asked == ["asked"]


def test_the_read_only_window_marks_its_reasons_and_asks_at_the_click(
    qtbot: Any, tmp_path: Path
) -> None:
    window, _writer, _lease, _threads, _transport, questions = _read_only(qtbot, tmp_path)
    reason = window.track_menu_controller.change_blocker("files")
    assert isinstance(reason, ReadOnlyReason)
    undo = window.writer_lease_controller.unrouted_tool_reason("undo this change")
    assert isinstance(undo, ReadOnlyReason)

    ask_at_click(reason)
    _idle(qtbot, window)

    assert [ask.action for ask in questions.asked] == ["change files"]


# -- round 2: one click, one box, named by the action --------------------------------------------


@pytest.mark.parametrize(
    ("changes", "action"),
    [("files", "save the artist image"), ("records", "change Plex playlists")],
)
def test_one_click_asks_once_by_the_action_s_name(
    qtbot: Any, tmp_path: Path, changes: str, action: str
) -> None:
    window, _writer, _lease, _threads, _transport, questions = _read_only(
        qtbot, tmp_path, answer=None
    )
    _publish(tmp_path)
    lease = window.writer_lease_controller
    window.status_label.setText("")
    # The blocker asks by the action's name; the dialog then shows the same reason, and may
    # call its blocker a second time, in the same click.
    reason = lease.ask_if_read_only(window.track_menu_controller.change_blocker(changes), action)
    report_blocker(reason or "", window.status_label.setText)
    again = lease.ask_if_read_only(window.track_menu_controller.change_blocker(changes), action)
    report_blocker(again or "", window.status_label.setText)
    _idle(qtbot, window)
    _flush(qtbot)

    assert [ask.action for ask in questions.asked] == [action]
    assert "will not ask" not in window.status_label.text()


def test_lyrics_written_here_ask_at_save_while_read_only(qtbot: Any, tmp_path: Path) -> None:
    from tests.ui.test_v097_write_access_question import HELPER

    window, _writer, _lease, _threads, _transport, questions = _read_only(qtbot, tmp_path, HELPER)
    blocker = window.reviewer_decisions_controller.local_write_blocker("save the lyrics")

    reason = blocker((Path("C:/Synthetic/Song.mp3"),))

    assert reason, "refused before anything is written"
    assert [ask.action for ask in questions.asked] == ["save the lyrics"]


def test_a_click_while_the_question_is_open_says_it_did_not_start(
    qtbot: Any, tmp_path: Path
) -> None:
    from tests.ui.test_v097_write_access_question import HELPER

    window, _writer, _lease, _threads, _transport, questions = _read_only(
        qtbot, tmp_path, HELPER, answer=None
    )
    controller = window.writer_lease_controller
    controller.ask_to_write("approve")
    controller._write_question = SimpleNamespace(  # type: ignore[assignment]
        raise_=lambda: None, activateWindow=lambda: None, close=lambda: None
    )
    _flush(qtbot)  # a later click (another event)
    window.status_label.setText("Not written · This window is read-only.")

    controller.ask_to_write("write loudness tags", retry=lambda: None)

    assert len(questions.asked) == 1
    text = window.status_label.text()
    assert text.startswith("Not written · This window is read-only.")
    assert "write loudness tags did not start: answer the open question first" in text


def test_the_loudness_retry_follows_the_preview_it_was_clicked_on(qtbot: Any) -> None:
    from beatneat.ui.loudness_dialog import LoudnessDialog
    from beatneat.ui.write_access_question import GONE

    dialog = LoudnessDialog.__new__(LoudnessDialog)
    QDialog.__init__(dialog)
    qtbot.addWidget(dialog)
    dialog._preview = {"confirmation_id": "synthetic-preview"}
    dialog.show()
    assert dialog._clicked_preview() == "synthetic-preview"
    dialog._preview = {}
    assert dialog._clicked_preview() is None, "a reset preview no longer matches the click"
    dialog.hide()
    assert dialog._clicked_preview() is GONE
