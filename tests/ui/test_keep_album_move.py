"""A person can leave a stopped album move in place only after checking its files."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from threading import Event, get_ident
from typing import Any
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtWidgets import QDialog, QPushButton

from beatneat.application.recovery_attention import RecoveryAttention, RecoveryAttentionReport
from beatneat.automation.desktop_server import DesktopServer
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.main_window import MainWindow
from beatneat.ui.service_task import TaskRunner

KEEP = "history.recovery_attention.keep_album_move"
PREVIEW = KEEP + ".preview"
TITLE = "Leave these files as they are"
CONFIRMATION = "b" * 32
STOPPED = RecoveryAttention(
    category="filename",
    operation_id="f" * 32,
    transaction_kind="album_move",
    event_type="RECOVERY_REQUIRED",
    stage="Recovery required",
    severity="failure",
    occurred_at=datetime(2026, 8, 4, tzinfo=UTC),
    path="M:/Coast/First.mp3",
    detail="Check the files before continuing.",
)


def _preview() -> dict[str, Any]:
    return {
        "operation_id": STOPPED.operation_id,
        "state": "RECOVERY_REQUIRED",
        "confirmation_id": CONFIRMATION,
        "media_changed": False,
        "locations": [
            {
                "ordinal": 0,
                "kind": "song",
                "source": "M:/Coast/First.mp3",
                "target": "M:/Beach/First.mp3",
                "where": "destination",
                "message": "Song First.mp3 is at its new name.",
            },
            {
                "ordinal": 1,
                "kind": "cover",
                "source": "M:/Coast/Cover & Art.jpg",
                "target": "M:/Beach/Cover & Art.jpg",
                "where": "both",
                "message": "Cover & Art.jpg is at both names.",
            },
        ],
    }


@pytest.fixture
def window(qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[MainWindow]:
    start = TaskRunner.start

    def only_recovery(runner: TaskRunner, phase: str, work: Any) -> bool:
        return phase in {KEEP, PREVIEW} and start(runner, phase, work)

    monkeypatch.setattr(TaskRunner, "start", only_recovery)
    engine = create_database(tmp_path / "library.sqlite3")
    found = MainWindow(create_session_factory(engine), defer_startup_work=True)
    qtbot.addWidget(found)
    yield found
    found.close()
    engine.dispose()


def _wire(window: MainWindow, monkeypatch: pytest.MonkeyPatch, *, remote: bool = False) -> Mock:
    service = Mock()
    service.derived_writes_allowed.return_value = not remote
    server = Mock(spec=DesktopServer)
    monkeypatch.setattr(window, "_create_ui_automation_service", lambda: service)
    monkeypatch.setattr(window.writer_lease_controller, "connect_tool_server", lambda: server)
    return server.call if remote else service.invoke


def _select(window: MainWindow, *items: RecoveryAttention) -> Any:
    history = window.history_controller
    history.render_recovery_attention(RecoveryAttentionReport(items=items))
    history.recovery_attention_table.selectRow(0)
    return history.keep_album_move_button


def test_leave_a_real_stopped_move_from_recovery_attention(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from tests.unit.automation.test_keep_album_move import _attention, _tree, _writer

    from beatneat.application.recovery_attention import album_move_notices
    from beatneat.db.move_journal import MoveJournal

    with _writer(tmp_path) as service:
        operation, folder, pairs = _attention(service, tmp_path, monkeypatch)
        before = _tree(folder)
        (item,) = album_move_notices(service.session_factory, limit=10)
        assert item.operation_id == operation
        monkeypatch.setattr(window, "_create_ui_automation_service", lambda: service)
        button = _select(window, item)
        assert button.isEnabled() and not button.isHidden()
        button.click()
        dialog = window.history_controller.keep_album_move_dialog
        qtbot.waitUntil(dialog.checked.isEnabled, timeout=15_000)
        display = dialog.files.toPlainText()
        for _, source, target in pairs:
            assert str(source) in display and str(target) in display
        dialog.note.setText("Checked both names.")
        dialog.checked.click()
        dialog.confirm.click()
        qtbot.waitUntil(lambda: dialog.result() == QDialog.DialogCode.Accepted, timeout=15_000)
        saved = MoveJournal(service.session_factory).load(operation)
        assert saved.last.phase == "KEPT"
        assert saved.last.details["note"].endswith("Checked both names.")
        assert not album_move_notices(service.session_factory, limit=10)
        assert _tree(folder) == before


def test_only_one_stopped_album_can_offer_the_choice(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    invoke = _wire(window, monkeypatch)
    history = window.history_controller
    for item in (
        replace(STOPPED, event_type="INTENT", stage="Waiting", severity="attention"),
        replace(STOPPED, transaction_kind="file_apply", category="file"),
        replace(STOPPED, transaction_kind="filename_rename"),
    ):
        button = _select(window, item)
        assert button.isHidden() and not button.isEnabled()
        button.click()
    button = _select(window, STOPPED, replace(STOPPED, operation_id="a" * 32))
    assert not button.isHidden() and button.isEnabled()
    flags = QItemSelectionModel.SelectionFlag
    history.recovery_attention_table.selectionModel().select(
        history.recovery_attention_model.index(1, 0), flags.Select | flags.Rows
    )
    assert button.isHidden() and not button.isEnabled()
    history.recovery_attention_table.activated.emit(history.recovery_attention_model.index(0, 0))
    history.recovery_attention_table.clearSelection()
    assert button.isHidden() and not button.isEnabled()
    invoke.assert_not_called()


def test_safe_mode_explains_why_it_cannot_record_a_decision(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    invoke = _wire(window, monkeypatch)
    monkeypatch.setattr(window, "_safe_mode", True)
    button = _select(window, STOPPED)
    assert not button.isEnabled() and "Safe Mode" in button.toolTip()
    history = window.history_controller
    history.recovery_attention_table.activated.emit(history.recovery_attention_model.index(0, 0))
    assert history.keep_album_move_dialog is None
    invoke.assert_not_called()


@pytest.mark.parametrize("remote", [False, True], ids=["history-local", "activity-server"])
def test_preview_then_explicit_confirmation_refreshes_both_views(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch, remote: bool
) -> None:
    invoke = _wire(window, monkeypatch, remote=remote)
    history = window.history_controller
    ui_thread = get_ident()

    def writer(operation: str, arguments: dict[str, str]) -> dict[str, Any]:
        assert get_ident() != ui_thread
        if operation == PREVIEW:
            return _preview()
        return {
            "operation_id": arguments["operation_id"],
            "outcome": "kept",
            "media_changed": False,
        }

    invoke.side_effect = writer
    refresh = Mock()
    activity = Mock()
    monkeypatch.setattr(history, "after_recovery_resolution", refresh)
    monkeypatch.setattr(window.activity_controller, "mark_stale", activity)
    kind = "album_move_undo" if remote else "album_move"
    button = _select(window, replace(STOPPED, transaction_kind=kind))
    assert button.text() == TITLE and button.accessibleName() == TITLE
    if remote:
        details = window.activity_workspace.findChild(
            QPushButton, "activityInterruptedDetailsButton"
        )
        assert details is not None
        details.click()
    else:
        history.history_workspace.open_recovery_attention_button.click()
    assert history.history_tabs.currentWidget() is history.history_workspace.recovery_attention_tab
    history.recovery_attention_table.selectRow(0)
    if remote:
        qtbot.keyClick(history.recovery_attention_table, Qt.Key.Key_Return)
    else:
        qtbot.keyClick(button, Qt.Key.Key_Space)
    dialog = history.keep_album_move_dialog
    qtbot.waitUntil(dialog.checked.isEnabled, timeout=15_000)
    invoke.assert_called_once_with(PREVIEW, {"operation_id": STOPPED.operation_id})
    assert dialog.files.isReadOnly()
    text = dialog.files.toPlainText()
    for location in _preview()["locations"]:
        for key in ("message", "source", "target"):
            assert location[key] in text
    assert STOPPED.operation_id not in text and CONFIRMATION not in text
    assert dialog.checked.text() == "I checked these files and leave them where they are."
    for widget in (dialog.files, dialog.checked, dialog.confirm, dialog.cancel, dialog.note):
        assert widget.accessibleName()
        assert widget.focusPolicy() != Qt.FocusPolicy.NoFocus
    assert not dialog.confirm.isEnabled()
    dialog.confirm.click()
    expected = {"operation_id": STOPPED.operation_id, "confirmation_id": CONFIRMATION}
    if not remote:
        assert dialog.note.maxLength() == 500
        dialog.note.setText("I checked the cover too.")
        expected["note"] = dialog.note.text()
    qtbot.keyClick(dialog.checked, Qt.Key.Key_Space)
    qtbot.keyClick(dialog.note, Qt.Key.Key_Return)
    assert dialog.confirm.isEnabled() and not dialog.confirm.isDefault()
    assert dialog.confirm.text() == TITLE
    assert invoke.call_count == 1
    qtbot.keyClick(dialog.confirm, Qt.Key.Key_Space)
    dialog.confirm.click()
    qtbot.waitUntil(lambda: refresh.called, timeout=15_000)
    assert invoke.call_count == 2
    invoke.assert_called_with(KEEP, expected)
    refresh.assert_called_once_with()
    activity.assert_called_once_with()


def test_cancel_drops_a_late_preview_and_escape_never_confirms(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    invoke = _wire(window, monkeypatch)
    release = Event()

    def delayed(*_args: object) -> dict[str, Any]:
        assert release.wait(15)
        return _preview()

    invoke.side_effect = delayed
    button = _select(window, STOPPED)
    button.click()
    dialog = window.history_controller.keep_album_move_dialog
    try:
        qtbot.waitUntil(lambda: invoke.called, timeout=15_000)
        dialog.cancel.click()
        assert not dialog.isVisible()
    finally:
        release.set()
    qtbot.waitUntil(lambda: not dialog.request.busy, timeout=15_000)
    assert not dialog.files.toPlainText() and not dialog.confirm.isEnabled()
    button.click()
    dialog = window.history_controller.keep_album_move_dialog
    qtbot.waitUntil(dialog.checked.isEnabled, timeout=15_000)
    dialog.checked.click()
    qtbot.keyClick(dialog, Qt.Key.Key_Escape)
    assert dialog.result() == QDialog.DialogCode.Rejected
    assert [call.args[0] for call in invoke.call_args_list] == [PREVIEW, PREVIEW]


def test_wrong_preview_and_refusal_cannot_authorize_a_retry(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    invoke = _wire(window, monkeypatch)
    reason = "The files changed. Check them again."
    invoke.side_effect = [
        {**_preview(), "operation_id": "a" * 32},
        {**_preview(), "locations": [*_preview()["locations"], {}]},
        {**_preview(), "state": "INTENT"},
        {**_preview(), "media_changed": True},
        _preview(),
        ValueError(reason),
    ]
    button = _select(window, STOPPED)
    for _ in range(4):
        button.click()
        dialog = window.history_controller.keep_album_move_dialog
        qtbot.waitUntil(lambda current=dialog: not current.request.busy, timeout=15_000)
        assert not dialog.checked.isEnabled() and not dialog.confirm.isEnabled()
        dialog.cancel.click()
    button.click()
    dialog = window.history_controller.keep_album_move_dialog
    qtbot.waitUntil(dialog.checked.isEnabled, timeout=15_000)
    dialog.checked.click()
    dialog.confirm.click()
    qtbot.waitUntil(lambda: reason in dialog.status.text(), timeout=15_000)
    assert not dialog.confirm.isEnabled() and not dialog.checked.isEnabled()
    dialog.confirm.click()
    dialog.cancel.click()
    assert invoke.call_count == 6


def test_refresh_removes_a_preview_when_its_entry_is_no_longer_stopped(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    invoke = _wire(window, monkeypatch)
    invoke.return_value = _preview()
    _select(window, STOPPED).click()
    history = window.history_controller
    dialog = history.keep_album_move_dialog
    qtbot.waitUntil(dialog.checked.isEnabled, timeout=15_000)
    dialog.checked.click()
    history.render_recovery_attention(RecoveryAttentionReport(items=()))
    assert not dialog.isVisible()
    dialog.confirm.click()
    invoke.assert_called_once_with(PREVIEW, {"operation_id": STOPPED.operation_id})
