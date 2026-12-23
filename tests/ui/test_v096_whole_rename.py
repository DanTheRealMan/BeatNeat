"""Whole-library Rename has a dedicated scope, one question and per-album Undo."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QPushButton

from beatneat.application.activity_feed import ActivityEntry
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.operation_run_repository import RunCard
from beatneat.ui.main_window import MainWindow
from beatneat.ui.service_task import TaskRunner


@pytest.fixture
def window(qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[MainWindow]:
    monkeypatch.setattr(TaskRunner, "start", lambda *_a, **_kw: False)
    engine = create_database(tmp_path / "names.sqlite3")
    found = MainWindow(create_session_factory(engine), defer_startup_work=True)
    qtbot.addWidget(found)
    yield found
    found.close()
    engine.dispose()


def test_both_entries_open_the_same_preview_without_a_selection(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = window.library_workspace
    workspace._fill_folder_menu()
    action = workspace.folder_button.folder_menu.findChild(QAction, "libraryRenameWholeAction")
    assert action and action.text() == "Rename whole library…"
    window.settings_workspace.open_field("naming_template")
    link = window.settings_workspace.findChild(QPushButton, "renameWholeLibraryButton")
    assert link and link.text() == action.text()
    monkeypatch.setattr(window, "_safe_mode", True)
    for entry in (action.trigger, link.click):
        window.status_label.clear()
        entry()
        assert "Safe Mode" in window.status_label.text()


def test_album_move_recovery_is_visible_without_any_resolution_buttons(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.recovery_attention import RecoveryAttention, RecoveryAttentionReport
    from beatneat.ui.recovery_notice import notice_text

    item = RecoveryAttention(
        category="filename",
        operation_id="f" * 32,
        transaction_kind="album_move",
        event_type="INTENT",
        stage="Waiting",
        severity="attention",
        occurred_at=datetime.now(UTC),
        path="M:/Coast/First.mp3",
        detail="The album move is waiting for recovery.",
    )
    report = RecoveryAttentionReport(items=(item,))
    history = window.history_controller
    history.render_recovery_attention(report)
    summary = notice_text(report)
    assert "First.mp3" in summary and "Check and resolve" not in summary
    assert not window.activity_workspace.interrupted_banner.isHidden()
    assert window.activity_workspace.check_button.isHidden()
    assert history.recovery_attention_model.rowCount() == 1
    history.recovery_attention_table.selectRow(0)
    assert not history.check_recovery_entries_button.isEnabled()
    assert not history.reconcile_recovery_inventory_button.isEnabled()
    assert not history.open_recovery_items_in_review_button.isEnabled()
    assert history.recovery_entry_ids() == ()
    calls = []
    monkeypatch.setattr(window, "open_recovery_check", lambda ids: calls.append(ids))
    history._check_recovery_row(history.recovery_attention_model.index(0, 0))
    window.activity_controller.check_interrupted()
    assert not calls
    other = replace(item, transaction_kind="file_apply", category="file", operation_id="e" * 32)
    history.render_recovery_attention(RecoveryAttentionReport(items=(item, other)))
    window.activity_controller.check_interrupted()
    assert calls == [[other.operation_id]]


def test_both_views_load_files_and_steps_for_album_recovery() -> None:
    from beatneat.ui.activity_workspace import JOURNAL_TABS, STEP_JOURNALS
    from beatneat.ui.home_activity import expandable, needs_detail

    now = datetime.now(UTC)
    entry = ActivityEntry(
        key="album_move_recovery:first",
        kind="stopped",
        filters=("file_changes",),
        title="Album move is waiting",
        detail="First.mp3",
        at=now,
        first_at=now,
        outcome="interrupted",
        journal="album_move_recovery",
        source="whole_rename",
        operation_ids=("first",),
    )
    assert JOURNAL_TABS.get(entry.journal) == "recovery_attention"
    assert expandable(entry) and needs_detail(entry)
    assert entry.journal in STEP_JOURNALS


def test_activity_uses_the_album_receipt_even_when_it_is_not_the_latest(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime.now(UTC)
    row = ActivityEntry(
        key="filename:first",
        kind="write",
        filters=(),
        title="Renamed",
        detail="",
        at=now,
        first_at=now,
        journal="filename",
        source="whole_rename",
        operation_ids=("first",),
        undo_operation_id="first",
        undo_operation="library.rename.undo",
    )
    seen: list[tuple[str, Any]] = []
    monkeypatch.setattr(window.shell, "undo_blocked_reason", lambda: "")
    controller = window.activity_controller
    lease = window.writer_lease_controller
    monkeypatch.setattr(lease, "tool_server_holder", lambda: None)
    monkeypatch.setattr(lease, "unrouted_tool_reason", lambda: None)
    monkeypatch.setattr(lease, "change_refused", lambda *_args, **_options: False)
    monkeypatch.setattr(
        controller._undo_runner, "start", lambda phase, work: seen.append((phase, work)) or True
    )
    assert controller.can_undo(row)
    assert not controller.can_undo(replace(row, outcome="undone"))
    assert not controller.can_undo(replace(row, undo_operation_id="other"))
    assert not controller.can_undo(replace(row, outcome="running"))
    controller.undo(row)
    assert [call[0] for call in seen] == ["library.rename.undo.preview"]
    prompts = []
    monkeypatch.setattr(
        "beatneat.ui.activity_wiring.confirm_write",
        lambda _parent, spec: prompts.append(spec) or True,
    )
    controller._undo_runner.succeeded.emit(
        seen[0][0],
        {
            "operation_id": "first",
            "restored_paths": ["M:/Music/a.mp3"],
            "move_without_copy": True,
        },
    )
    assert [call[0] for call in seen] == ["library.rename.undo.preview", "library.rename.undo"]
    assert "M:/Music/a.mp3" in prompts[0].plain_text()
    assert "without a copy" in prompts[0].plain_text()


def _ready(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch, **summary: object
) -> tuple[Any, list[Any]]:
    from beatneat.ui.whole_rename_dialog import WholeRenameDialog

    dialog = WholeRenameDialog(window, blocker=lambda: "")
    calls: list[Any] = []
    monkeypatch.setattr(dialog.preview, "start", lambda: calls.append("preview") or True)
    monkeypatch.setattr(dialog.pages, "call", lambda op, args: calls.append((op, args)) or True)
    monkeypatch.setattr(dialog.execute, "start", lambda args: calls.append(args) or True)
    dialog.begin()
    assert calls == ["preview"] and not dialog.confirm.isEnabled()
    result = {
        "preview_id": "a" * 64,
        "confirmation_id": "b" * 64,
        "copy_confirmation_id": "c" * 64,
        "naming_template": "{album}< ({year})>/{title}.mp3",
        "roots": ["M:/Music", "M:/Other"],
        "songs": dict(move=50000, unchanged=2, held=1, unavailable=1),
        "albums": dict(move=5000, unchanged=1, held=1, unavailable=1),
        "playlist_count": 8,
        "approvals_reopened": 4,
        "media_server_warning": "Some playlist entries may disappear.",
        "copy_albums": 7,
        "recovery": {"files": 70, "bytes": 1000, "headline": "Minimal", "allowed": True},
        "copy_recovery": {"files": 50000, "bytes": 90000, "headline": "Full", "allowed": True},
    }
    dialog.preview.finished.emit({"status": "completed", "result": {**result, **summary}})
    assert calls[-1] == (
        "library.rename.batch.items",
        {"preview_id": "a" * 64, "kind": "all", "offset": 0, "limit": 100},
    )
    assert not dialog.confirm.isEnabled()
    return dialog, calls


def _page(dialog: Any) -> None:
    dialog.pages.succeeded.emit(
        "library.rename.batch.items",
        {
            "total": 50004,
            "items": [
                {
                    "source": "M:/Music/a.mp3",
                    "target": "M:/Music/b.mp3",
                    "album": "A",
                    "status": "move",
                    "reason": "A name changed",
                    "copy_reason": "Needs a copy",
                    "operation_id": None,
                }
                for _ in range(100)
            ],
        },
    )


def test_shared_playlist_warnings_group_all_albums_even_across_other_warnings(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog, _ = _ready(window, monkeypatch)
    reason = (
        "2 albums wait because Morning.m3u names them all. Rename them together in one selection."
    )
    group = dict(shared_playlist="M:/Music/Morning.m3u", status="held", reason=reason)
    dialog.pages.succeeded.emit(
        "library.rename.batch.items",
        {
            "total": 3,
            "items": [
                dict(group, album="Sea", album_key="1"),
                dict(album="Snow", album_key="2", status="held", reason="Check the cover."),
                dict(group, album="Mist", album_key="3"),
            ],
        },
    )
    assert dialog.rows.topLevelItemCount() == 2
    first = dialog.rows.topLevelItem(0)
    assert "Morning.m3u" in first.text(0) and first.text(4) == reason
    assert first.isExpanded() and first.childCount() == 2
    assert [first.child(i).text(0) for i in range(2)] == ["Sea", "Mist"]
    dialog.rows.setCurrentItem(first.child(1))
    assert "Mist" in dialog.details.toPlainText() and reason in dialog.details.toPlainText()


@pytest.mark.parametrize("keep", [False, True])
def test_the_copy_box_selects_one_approved_plan(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch, keep: bool
) -> None:
    dialog, calls = _ready(window, monkeypatch)
    _page(dialog)
    assert not dialog.copies.isChecked()
    assert dialog.question.text() == "Rename 50,000 songs in 5,000 albums?"
    assert "Minimal" in dialog.storage.text()
    assert not dialog.confirm.isDefault()
    if keep:
        dialog.copies.click()
        assert "Full" in dialog.storage.text()
    dialog.confirm.click()
    dialog.confirm.click()
    assert calls[2:] == [{"confirmation_id": ("c" if keep else "b") * 64, "keep_copies": keep}]


def test_a_later_page_must_load_before_confirmation(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog, calls = _ready(window, monkeypatch)
    _page(dialog)
    dialog.next_page.click()
    assert calls[-1][1]["offset"] == 100
    assert not dialog.confirm.isEnabled()
    dialog.pages.failed.emit("library.rename.batch.items", "Changed")
    assert not dialog.confirm.isEnabled()
    assert "Changed" in dialog.status.text()
    dialog.filter.setCurrentIndex(dialog.filter.findData("held"))
    assert calls[-1][1]["offset"] == 0 and calls[-1][1]["kind"] == "held"


def test_the_question_names_reopened_approvals_and_server_effects_for_both_choices(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog, _ = _ready(window, monkeypatch)
    _page(dialog)
    for keep in (False, True):
        dialog.copies.setChecked(keep)
        assert "4 approved songs go back to Review" in dialog.storage.text()
        assert "Some playlist entries may disappear." in dialog.storage.text()
        assert dialog.storage.text() in dialog.confirm.accessibleDescription()


def test_a_short_response_cannot_skip_the_rest_of_a_page(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog, _ = _ready(window, monkeypatch)
    dialog.pages.succeeded.emit("library.rename.batch.items", {"total": 300, "items": [{}]})
    assert not dialog.confirm.isEnabled()
    assert not dialog.next_page.isEnabled()


@pytest.mark.parametrize(
    "operation", ["library.rename.batch.preview", "library.rename.batch.execute"]
)
def test_home_continue_after_a_restart_shows_the_same_run_without_a_new_confirmation(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    from beatneat.ui.operation_run_job import OperationRunJob
    from beatneat.ui.whole_rename_dialog import WholeRenameDialog

    resumed = []
    monkeypatch.setattr(
        OperationRunJob,
        "continue_run",
        lambda run, run_id: resumed.append((run.operation, run_id)) or True,
    )
    monkeypatch.setattr(OperationRunJob, "start", lambda *_args: pytest.fail("Started a new run"))
    monkeypatch.setattr(window.library_page, "_whole_rename_blocker", lambda: "")
    card = RunCard("existing", operation, "paused", 5, 30, None, "", can_continue=True)
    assert window.shell.run_controls.continue_(card)
    assert resumed == [(operation, "existing")]
    dialog = window.findChild(WholeRenameDialog, "wholeRenameDialog")
    assert dialog and dialog.isVisible() and not dialog.confirm.isEnabled()
    dialog.close()


@pytest.mark.parametrize("estimate", [None, 4800.0])
def test_read_pass_and_estimate_use_the_library_measurement(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch, estimate: float | None
) -> None:
    dialog, _ = _ready(window, monkeypatch, read_bytes=5 * 1024**3, estimate_seconds=estimate)
    _page(dialog)
    for copies in (True, False):
        dialog.copies.setChecked(copies)
        description = dialog.confirm.accessibleDescription()
        assert "5.0 GiB" in description and "one full read" in description
        assert "first albums" in description
        assert ("about 1 h 20 min" in description) == (estimate is not None)


def test_unavailable_copy_plan_never_promises_a_backup(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog, calls = _ready(
        window,
        monkeypatch,
        copy_confirmation_id=None,
        copy_recovery={"files": 50000, "bytes": 90000, "headline": "No room", "allowed": False},
    )
    _page(dialog)
    dialog.copies.click()
    assert "No room" in dialog.storage.text()
    assert "keeps verified copies" not in dialog.storage.text()
    dialog.confirm.click()
    assert not dialog.confirm.isEnabled() and len(calls) == 2


def test_desktop_follows_measured_read_rate_instead_of_counting_each_album_equally(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog, _ = _ready(window, monkeypatch)
    _page(dialog)
    dialog.confirm.click()
    job = dialog.execute
    assert dialog.preview.job.unit == "steps"
    assert job.job.unit == "albums"
    job.job.begin(5000)
    job.job.advance(1)
    job.run = {"status": "running", "progress": {"eta_seconds": 4800, "message": "Album 2"}}
    job.changed.emit()
    assert "about 1 h 20 min left" in job.job.line()
    assert "Album 2" in dialog.status.text()
    job.run = {"status": "paused"}
    job.job.state = "paused"
    assert job.job.progress.eta_seconds() is None
