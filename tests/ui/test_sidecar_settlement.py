"""A comparison never turns into an ordinary Undo or a silent file change."""

from __future__ import annotations

import base64
from dataclasses import replace
from datetime import UTC, datetime
from functools import partial
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QPlainTextEdit, QPushButton
from tests.unit.application.test_album_cover_plan import picture

from beatneat.application.activity_feed import (
    SETTLEMENT_EXECUTE,
    SETTLEMENT_PREVIEW,
    SETTLEMENT_UNDO,
    ActivityEntry,
    ActivityTrack,
)
from beatneat.automation.desktop_server import DesktopServerUnavailable
from beatneat.ui import activity_wiring
from beatneat.ui.activity_wiring import ActivityController, tool_undo_spec
from beatneat.ui.activity_workspace import ActivityRow, UndoState
from beatneat.ui.home_activity import HomeActivityRow
from beatneat.ui.sidecar_settlement_dialog import SidecarSettlementDialog, checked_preview

PARENT = "1" * 32
TOKEN = "2" * 32
TARGET = r"C:\Synthetic\folder.jpg"


def _entry() -> ActivityEntry:
    now = datetime.now(UTC)
    return ActivityEntry(
        "album_cover_file:" + PARENT,
        "stopped",
        ("artwork",),
        "Album cover needs recovery · Album",
        TARGET,
        now,
        now,
        outcome="failed",
        journal="album_cover_file",
        source="album_cover_file",
        operation_ids=(PARENT,),
        undo_operation=SETTLEMENT_PREVIEW,
        undo_operation_id=PARENT,
        tracks=(ActivityTrack("Album", "Check recovery.", TARGET),),
    )


def _preview():
    def shown(colour: str, checksum: str):
        return {
            "name": "folder.jpg",
            "state": "present",
            "size_bytes": 2048,
            "modified_at": "2026-12-12T15:31:00+00:00",
            "sha256": checksum * 64,
            "picture": base64.b64encode(picture(colour)).decode("ascii"),
        }

    return {
        "status": "ready",
        "family": "album_cover",
        "operation_id": PARENT,
        "confirmation_id": TOKEN,
        "target": TARGET,
        "recovery_folder": r"C:\Synthetic\Recovery",
        "current": shown("green", "a"),
        "earlier": shown("blue", "b"),
        "choices": [
            {"choice": "keep", "label": "Keep the one in the folder"},
            {"choice": "restore", "label": "Put the earlier one back"},
        ],
        "details": "SHA-256 " + ("a" * 64) + "\nSHA-256 " + ("b" * 64),
    }


def test_both_views_offer_a_comparison_and_respect_the_writer(qtbot):
    entry = _entry()
    controller = _controller()
    assert ActivityController.can_undo(controller, entry)
    callbacks = Mock()
    row = ActivityRow(entry, callbacks, UndoState(lambda _: True))
    home = HomeActivityRow(
        entry,
        first=True,
        can_undo=True,
        undo_enabled=True,
        undo_reason="",
        on_undo=callbacks.undo,
        on_view=Mock(),
    )
    for widget, button in ((row, row.action_button), (home, home.undo_button)):
        qtbot.addWidget(widget)
        assert button is not None and button.text() == "Settle this…"
        assert "Settle this" in button.accessibleName() and "Undo" not in button.toolTip()
        button.click()
        callbacks.undo.assert_called_once_with(entry)
        callbacks.undo.reset_mock()
    row.apply_undo(UndoState(lambda _: True, False, "Writer busy"))
    home.apply_undo(True, False, "Writer busy")
    for button in row.action_button, home.undo_button:
        assert not button.isEnabled() and button.toolTip() == "Writer busy"


@pytest.mark.parametrize("choice", ["cancel", "keep", "restore"])
def test_comparison_shows_both_files_with_no_default_write(qtbot, choice):
    preview = checked_preview(_entry(), _preview())
    dialog = SidecarSettlementDialog(None, preview)
    qtbot.addWidget(dialog)
    dialog.resize(620, 470)
    dialog.show()
    assert dialog.choice is None
    assert not dialog.keep_button.isDefault() and not dialog.restore_button.isDefault()
    labels = dialog.findChildren(QLabel)
    assert sum(not label.pixmap().isNull() for label in labels) == 2
    words = "\n".join(label.text() for label in labels)
    assert words.count("folder.jpg") >= 2
    assert words.count("2.05 KB") == 2 and words.count("2026") == 2
    assert "a" * 64 not in words
    assert dialog.keep_button.text() == preview["choices"][0]["label"]
    assert dialog.restore_button.text() == preview["choices"][1]["label"]
    dialog.details_button.click()
    assert dialog.details.isVisible() and dialog.details.toPlainText() == preview["details"]
    assert dialog.details.isReadOnly()
    if choice == "cancel":
        qtbot.keyClick(dialog, Qt.Key.Key_Escape)
        assert dialog.choice is None
    else:
        getattr(dialog, f"{choice}_button").click()
        assert dialog.choice == choice
    assert not dialog.isVisible()


def test_opaque_nfo_and_missing_backup_show_only_safe_choices(qtbot):
    preview = _preview()
    preview["family"] = "plex_nfo"
    preview["current"].pop("picture")
    text = '<img src="file://never-open"> &amp;'
    preview["current"]["text"] = text
    preview["earlier"] = {"state": "unverified", "message": "No verified copy."}
    preview["choices"] = [{"choice": "keep", "label": "Keep the file in the folder"}]
    dialog = SidecarSettlementDialog(None, preview)
    qtbot.addWidget(dialog)
    assert any(widget.toPlainText() == text for widget in dialog.findChildren(QPlainTextEdit))
    assert dialog.restore_button is None
    assert all(not label.pixmap() for label in dialog.findChildren(QLabel))
    assert dialog.keep_button.text() == "Keep the file in the folder"
    assert all(button.minimumHeight() >= 24 for button in dialog.findChildren(QPushButton))


@pytest.mark.parametrize(
    "field,value",
    [
        ("target", "another.jpg"),
        ("operation_id", TOKEN),
        ("family", "plex_nfo"),
        ("confirmation_id", None),
        ("choices", []),
        ("current", None),
        ("status", "failed"),
    ],
)
def test_incomplete_or_other_comparison_is_never_actionable(field, value):
    with pytest.raises(ValueError):
        checked_preview(_entry(), {**_preview(), field: value})


def _controller(*, local=False):
    controller = Mock()
    controller._closed = False
    controller._window.shell.undo_blocked_reason.return_value = ""
    controller._window.writer_lease_controller.server_click.return_value = False
    if local:
        lease = controller._window.writer_lease_controller
        lease.tool_server_holder.return_value = None
        lease.unrouted_tool_reason.return_value = None
        lease.change_refused.return_value = False
    controller._undo_runner.busy = False
    controller._tool_undo = ActivityController._tool_undo
    for name in (
        "_undo_writer_blocker",
        "_on_tool_undo_failed",
        "_on_tool_undone",
        "_choose_sidecar",
        "_begin_undo",
    ):
        setattr(controller, name, partial(getattr(ActivityController, name), controller))
    return controller


@pytest.mark.parametrize("state", ["recovering", "ready"])
def test_an_undo_says_that_the_start_is_still_settling_before_it_asks(monkeypatch, state):
    """An Undo that runs in this window, as Artist names has one: it used to ask first and then
    show the database's own refusal."""

    controller = _controller(local=True)
    window = controller._window
    window.database_writer_state = state
    window.shell.undo_route.return_value = None
    said = "startup recovery is running; try again in a moment."
    # Only a window that can write has no reason to give.
    window.writer_lease_controller.unrouted_tool_reason.return_value = (
        said if state == "recovering" else None
    )
    asked = Mock(return_value=False)
    monkeypatch.setattr(activity_wiring, "confirm_write", asked)
    monkeypatch.setattr(activity_wiring, "tool_undo_spec", Mock())
    entry = replace(
        _entry(), undo_operation="library.artist_names.unify.undo", undo_operation_id=TOKEN
    )
    controller._tool_undo = lambda _entry: True

    ActivityController.undo(controller, entry)

    controller._undo_runner.start.assert_not_called()
    if state == "recovering":
        asked.assert_not_called()
        controller.workspace.show_notice.assert_called_once_with(said)
    else:
        asked.assert_called_once()


@pytest.mark.parametrize("local", [False, True])
@pytest.mark.parametrize("choice", [None, "keep", "restore"])
def test_choice_and_receipt_bind_to_the_preview_and_writer(monkeypatch, choice, local):
    controller = _controller(local=local)
    window = controller._window
    lease = window.writer_lease_controller
    call = (
        window._create_ui_automation_service.return_value.invoke
        if local
        else lease.connect_tool_server.return_value.run_operation
    )
    start = controller._undo_runner.start
    monkeypatch.setattr(activity_wiring, "ask_sidecar_choice", lambda *_args: choice)
    monkeypatch.setattr(activity_wiring, "confirm_write", Mock(side_effect=AssertionError))
    ActivityController.undo(controller, _entry())
    operation, work = start.call_args.args
    assert operation == SETTLEMENT_PREVIEW
    call.return_value = _preview()
    controller._on_tool_undone(operation, work(Mock()))
    call.assert_called_once()
    assert call.call_args.args == (operation, {"operation_id": PARENT})
    window.shell.announce.assert_not_called()
    if choice is None:
        assert start.call_count == 1
        return
    operation, work = start.call_args.args
    assert operation == SETTLEMENT_EXECUTE
    call.return_value = {
        "status": "settled" if choice == "restore" else "kept",
        "operation_id": TOKEN,
        "parent_operation_id": PARENT,
        "target": TARGET,
        "message": "Verified.",
    }
    controller._on_tool_undone(operation, work(Mock()))
    assert call.call_args.args == (operation, {"confirmation_id": TOKEN, "choice": choice})
    assert window.shell.announce.call_args.args[1] == "Verified."
    if local:
        assert lease.change_refused.call_count == 2
        lease.connect_tool_server.assert_not_called()
    else:
        assert lease.connect_tool_server.call_count == 2
        lease.connect_tool_server.return_value.call.assert_not_called()
        window._create_ui_automation_service.assert_not_called()


def test_lost_writer_or_another_receipt_never_implies_success(monkeypatch):
    controller = _controller()
    window = controller._window
    lease = window.writer_lease_controller
    monkeypatch.setattr(activity_wiring, "ask_sidecar_choice", lambda *_args: "restore")
    ActivityController.undo(controller, _entry())
    controller._on_tool_undone(SETTLEMENT_PREVIEW, _preview())
    operation, work = controller._undo_runner.start.call_args.args
    lease.connect_tool_server.return_value = None
    with pytest.raises(DesktopServerUnavailable):
        work(Mock())
    window._create_ui_automation_service.assert_not_called()
    controller._on_tool_undone(operation, {"status": "settled", "operation_id": "other"})
    window.shell.announce.assert_not_called()
    window._show_operation_warning.assert_called_once()


def test_undo_is_a_separate_confirmation_for_the_settlement(monkeypatch):
    entry = replace(
        _entry(), outcome="done", undo_operation=SETTLEMENT_UNDO, undo_operation_id=TOKEN
    )
    spec = tool_undo_spec(entry)
    assert "folder" in spec.summary and spec.confirm_label == "Undo this choice"
    controller = _controller()
    monkeypatch.setattr(activity_wiring, "confirm_write", lambda *_args: True)
    ActivityController.undo(controller, entry)
    operation, _ = controller._undo_runner.start.call_args.args
    assert operation == SETTLEMENT_UNDO
    controller._on_tool_undone(operation, {"status": "undone", "operation_id": PARENT})
    controller._window.shell.announce.assert_not_called()
    controller._window._show_operation_warning.assert_called_once()
