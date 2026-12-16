"""0.8.65: Activity's "Undo everything this batch wrote…" on a stopped Bulk Apply.

A Bulk Apply that stopped at one file keeps the files it wrote. Its row in Activity (the Apply's
own record) now offers to put all of them back: the preview is read off the GUI thread, the one
structured confirmation asks, and the batch Undo runs as a job with Pause, Continue and Cancel.
Once everything is back the row offers nothing. Synthetic files only.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox
from tests.unit.automation.test_v0863_rolled_back_approvals import _library
from tests.unit.automation.test_v0865_stopped_batch_undo import _stopped_batch

from beatneat.application import stopped_batch_undo as batch_undo
from beatneat.application.activity_feed import read_activity
from beatneat.automation.service import AutomationService
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.ui.activity_wiring import batch_undo_spec
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


def _stopped_apply_row(
    service: AutomationService,
    selections: list[dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    *,
    failing: int,
    when_stopped: str = "keep_written",
) -> str:
    """A desktop Bulk Apply that stopped: its own record (started, then failed) around the
    batch, as Review's Apply records it. Returns the batch's operation id."""

    store = WorkflowActivityEventStore(service.session_factory)
    workflow = uuid4().hex
    store.append(
        operation_kind="bulk_apply",
        event_type="STARTED",
        source_path="Approved selection",
        message="Bulk Apply started.",
        operation_id=workflow,
    )
    operation_id = _stopped_batch(
        service, selections, monkeypatch, failing=failing, when_stopped=when_stopped
    )
    store.append(
        operation_kind="bulk_apply",
        event_type="FAILED",
        source_path="Approved selection",
        message=(
            f"Bulk Apply stopped at file {failing + 1} of {len(selections)}: the writer refused "
            "the file. The files already written stay written."
        ),
        operation_id=workflow,
        occurred_at=datetime.now(UTC),
    )
    return operation_id


def _originals(selections: list[dict[str, str]]) -> dict[str, bytes]:
    return {item["path"]: Path(item["path"]).read_bytes() for item in selections}


def test_a_stopped_bulk_apply_row_puts_back_everything_it_wrote(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _library(tmp_path, "ui", 3)
    database = service.paths.database_path
    try:
        before = _originals(selections)
        operation_id = _stopped_apply_row(service, selections, monkeypatch, failing=2)
    finally:
        service.close()
    window = MainWindow(create_session_factory(create_database(database)))
    qtbot.addWidget(window)
    window.resize(1440, 900)
    try:
        window.navigation.setCurrentRow(int(Workspace.ACTIVITY))
        QApplication.processEvents()
        workspace = window.activity_workspace
        qtbot.waitUntil(
            lambda: any(entry.batch_undo_operation_id for entry in workspace.entries),
            timeout=15000,
        )
        entry = next(entry for entry in workspace.entries if entry.batch_undo_operation_id)
        assert entry.batch_undo_operation_id == operation_id
        assert entry.kind == "stopped"
        row = workspace.row(entry.key)
        assert row is not None
        button = row.action_button
        assert button is not None and button.objectName() == "activityBatchUndoButton"
        assert button.text() == "Undo everything this batch wrote…"
        assert button.property("kind") == "write" and button.property("writeAction")
        questions: list[str] = []

        def answer_yes(*args: Any, **_kwargs: Any) -> QMessageBox.StandardButton:
            questions.append(str(args[1]))
            return QMessageBox.StandardButton.Yes

        monkeypatch.setattr(QMessageBox, "question", answer_yes)
        controller = window.activity_controller
        button.click()
        qtbot.waitUntil(lambda: questions == ["Undo everything this batch wrote"], timeout=15000)
        qtbot.waitUntil(
            lambda: not controller._batch_runner.busy and not controller.batch_undo.running,
            timeout=30000,
        )

        assert _originals(selections) == before
        assert controller.batch_undo.job.state == "finished"
        assert controller.batch_undo.saved is None
        # Afterwards the stopped batch has nothing left written: its row offers nothing and says
        # why, and (0.8.65 review) it shows what the run recorded.
        feed = read_activity(window._session_factory)
        stopped = next(item for item in feed.entries if item.kind == "stopped")
        assert stopped.batch_undo_operation_id == operation_id
        assert stopped.batch_undo_blocked == batch_undo.ALL_PUT_BACK
        assert "Undo everything this batch wrote: 2 put back." in stopped.detail
        assert batch_undo.ALL_PUT_BACK in stopped.detail
    finally:
        window.close()


def test_declining_the_confirmation_changes_nothing(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _library(tmp_path, "decline", 3)
    database = service.paths.database_path
    try:
        _stopped_apply_row(service, selections, monkeypatch, failing=2)
        written = _originals(selections)
    finally:
        service.close()
    window = MainWindow(create_session_factory(create_database(database)))
    qtbot.addWidget(window)
    try:
        window.navigation.setCurrentRow(int(Workspace.ACTIVITY))
        workspace = window.activity_workspace
        qtbot.waitUntil(
            lambda: any(entry.batch_undo_operation_id for entry in workspace.entries),
            timeout=15000,
        )
        entry = next(entry for entry in workspace.entries if entry.batch_undo_operation_id)
        monkeypatch.setattr(
            QMessageBox, "question", lambda *_args, **_kwargs: QMessageBox.StandardButton.No
        )
        controller = window.activity_controller
        controller.undo_stopped_batch(entry)
        qtbot.waitUntil(lambda: "cancelled" in workspace.status_label.text(), timeout=15000)

        assert _originals(selections) == written
        assert not controller.batch_undo.running and controller.batch_undo.saved is None
    finally:
        window.close()


def test_a_bulk_apply_that_put_its_files_back_offers_no_batch_undo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _library(tmp_path, "rolled", 3)
    try:
        _stopped_apply_row(service, selections, monkeypatch, failing=2, when_stopped="put_back")

        feed = read_activity(service.session_factory)

        stopped = [item for item in feed.entries if item.kind == "stopped"]
        assert stopped and all(item.batch_undo_operation_id is None for item in stopped)
    finally:
        service.close()


def test_the_confirmation_lists_each_file_and_names_one_changed_since() -> None:
    preview = {
        "files": [
            {
                "name": "Album/03 Third.mp3",
                "source": "C:/Music/Album/03 Third.mp3",
                "member_operation_id": "c" * 32,
                "refused_reason": None,
            },
            {
                "name": "Album/02 Second.mp3",
                "source": "C:/Music/Album/02 Second.mp3",
                "member_operation_id": "b" * 32,
                "refused_reason": "the committed target has changed",
            },
        ],
        "left_out": [],
    }

    spec = batch_undo_spec("Batch Apply failed", preview)

    assert spec.kind == "write" and spec.title == "Undo everything this batch wrote"
    assert spec.button_label == "Put back 1 file"
    assert [row.track for row in spec.rows] == ["Album/03 Third.mp3", "Album/02 Second.mp3"]
    assert spec.rows[1].after == "left as it is: changed since"
    assert spec.problems == ("Album/02 Second.mp3: the committed target has changed",)
