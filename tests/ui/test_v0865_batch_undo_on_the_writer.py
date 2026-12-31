"""0.8.65 verification: "Undo everything this batch wrote" runs on the process that writes.

The automation server holds writing and the desktop only reads.
Before, the row's button was offered there; a click read every file, asked the owner to confirm
"Put back N files" and only then failed with the write lease's message. Now it runs on the
server, as Activity's other Undo actions do: the server checks the files, and its confirmation
binds what it offered. When no route reaches the process that writes (another window holds
writing), the button is unavailable and says why before anything is read or asked.

The first test is the verification's probe (672413cf8), renamed; the server in the second is an
``AutomationService`` on the same database, reached as the desktop reaches the real one.
Invented names only.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox
from tests.ui.desktop_server_stub import DesktopServerStub
from tests.ui.test_v0865_stopped_batch_undo_ui import _originals, _stopped_apply_row
from tests.unit.automation.test_v0863_rolled_back_approvals import _library

from beatneat.application.activity_feed import ActivityChunk, ActivityEntry
from beatneat.application.media_server_settings import NavidromeConnection
from beatneat.automation.service import AutomationService
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.writer_lease import WriterLease
from beatneat.ui import activity_wiring
from beatneat.ui.desktop_writer import DESKTOP_WRITER_KIND, DesktopWriter
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.writer_lease_controller import WriterLeaseController


def test_a_desktop_that_only_reads_never_asks_to_confirm_an_undo_it_cannot_run(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the server holding writing, the row's button is offered and enabled. A click reads
    every file, asks the owner to confirm "Put back N files", and only then fails with the
    write lease's message. Every other Undo in Activity either runs on the server that holds
    writing or says "Not started" before it asks. This one must do one of the two."""

    service, selections = _library(tmp_path, "read-only", 3)
    database = service.paths.database_path
    try:
        _stopped_apply_row(service, selections, monkeypatch, failing=2)
        written = {
            item["path"]: Path(item["path"]).read_bytes()
            for item in selections
            if Path(item["path"]).exists()
        }
    finally:
        service.close()
    server_engine = create_database(database)
    desktop_engine = create_database(database)
    server = WriterLease(server_engine, kind="automation API server", heartbeat_seconds=3600)
    lease = WriterLease(
        desktop_engine,
        kind=DESKTOP_WRITER_KIND,
        acquire_in_background=False,
        heartbeat_seconds=3600,
    )

    def no_recovery() -> int:
        raise AssertionError("a read-only desktop must not recover")

    window = None
    try:
        assert server.start()
        writer = DesktopWriter(lease, recover=no_recovery)
        assert writer.start() is False
        window = MainWindow(create_session_factory(desktop_engine))
        qtbot.addWidget(window)
        window.attach_database_writer(writer)
        window.resize(1440, 900)
        window.navigation.setCurrentRow(int(Workspace.ACTIVITY))
        QApplication.processEvents()
        workspace = window.activity_workspace
        qtbot.waitUntil(
            lambda: any(entry.batch_undo_operation_id for entry in workspace.entries),
            timeout=15000,
        )
        entry = next(entry for entry in workspace.entries if entry.batch_undo_operation_id)
        row = workspace.row(entry.key)
        assert row is not None
        button = row.action_button
        questions: list[str] = []

        def answer_yes(*args: Any, **_kwargs: Any) -> QMessageBox.StandardButton:
            questions.append(str(args[1]))
            return QMessageBox.StandardButton.Yes

        monkeypatch.setattr(QMessageBox, "question", answer_yes)
        controller = window.activity_controller
        offered = button is not None and button.isEnabled()
        if offered:
            assert button is not None
            button.click()
            qtbot.waitUntil(
                lambda: not controller._batch_runner.busy and not controller.batch_undo.running,
                timeout=30000,
            )
            qtbot.wait(200)

        now = {
            item["path"]: Path(item["path"]).read_bytes()
            for item in selections
            if Path(item["path"]).exists()
        }
        from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore

        heads = [
            (head.event_type, (head.payload.get("batch_undo") or {}).get("state"))
            for head in BulkFileTransactionEventStore(
                create_session_factory(server_engine)
            ).list_attention(limit=10)
        ]
        # The owner is not walked through a confirmation for an Undo this window cannot run.
        assert questions == [], (
            offered,
            questions,
            controller.batch_undo.job.state,
            "files changed" if now != written else "files unchanged",
            heads,
            lease.held,
        )
    finally:
        if window is not None:
            window.close()
        lease.stop()
        server.stop()
        server_engine.dispose()
        desktop_engine.dispose()


class _Server(DesktopServerStub):
    """The automation server that holds writing, as the desktop's writer lease reaches it."""

    def __init__(self, service: AutomationService) -> None:
        self.service = service
        self.operations: list[str] = []
        self.timeouts: list[float | None] = []

    def call(
        self, operation: str, arguments: Any, *, timeout: float | None = None
    ) -> dict[str, Any]:
        self.operations.append(operation)
        self.timeouts.append(timeout)
        return self.service.invoke(operation, dict(arguments))

    def run_operation(self, operation: str, arguments: Any, **_follow: Any) -> dict[str, Any]:
        self.operations.append(operation)
        return self.service.invoke(operation, dict(arguments))


def _read_only_window(
    qtbot: Any, database: Path, *, other: str
) -> tuple[MainWindow, WriterLease, WriterLease, Any]:
    """A desktop window that only reads while ``other`` (a lease kind) holds writing."""

    holder_engine = create_database(database)
    desktop_engine = create_database(database)
    holder = WriterLease(holder_engine, kind=other, heartbeat_seconds=3600)
    lease = WriterLease(
        desktop_engine,
        kind=DESKTOP_WRITER_KIND,
        acquire_in_background=False,
        heartbeat_seconds=3600,
    )
    assert holder.start()

    def no_recovery() -> int:
        raise AssertionError("a read-only desktop must not recover")

    writer = DesktopWriter(lease, recover=no_recovery)
    assert writer.start() is False
    window = MainWindow(create_session_factory(desktop_engine))
    qtbot.addWidget(window)
    window.attach_database_writer(writer)
    window.resize(1440, 900)
    window.navigation.setCurrentRow(int(Workspace.ACTIVITY))
    QApplication.processEvents()
    return window, holder, lease, holder_engine


def _batch_button(qtbot: Any, window: MainWindow) -> Any:
    workspace = window.activity_workspace
    qtbot.waitUntil(
        lambda: any(entry.batch_undo_operation_id for entry in workspace.entries),
        timeout=15000,
    )
    entry = next(entry for entry in workspace.entries if entry.batch_undo_operation_id)
    row = workspace.row(entry.key)
    assert row is not None and row.action_button is not None
    return row.action_button


def test_a_desktop_that_only_reads_runs_the_batch_undo_on_the_server(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _library(tmp_path, "on-server", 3)
    paths = service.paths
    try:
        before = _originals(selections)
        _stopped_apply_row(service, selections, monkeypatch, failing=2)
    finally:
        service.close()
    window, holder, lease, holder_engine = _read_only_window(
        qtbot, paths.database_path, other="automation API server"
    )
    server = _Server(
        AutomationService(
            paths=paths, engine=holder_engine, session_factory=create_session_factory(holder_engine)
        )
    )
    controller = window.activity_controller
    monkeypatch.setattr(
        window.writer_lease_controller, "connect_tool_server", lambda **_kwargs: server
    )

    def not_here() -> Any:
        raise AssertionError("the desktop that only reads ran the Undo itself")

    monkeypatch.setattr(window, "_create_ui_automation_service", not_here)
    questions: list[str] = []

    def answer_yes(*args: Any, **_kwargs: Any) -> QMessageBox.StandardButton:
        questions.append(str(args[1]))
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", answer_yes)
    try:
        button = _batch_button(qtbot, window)
        assert button.isEnabled(), button.toolTip()
        button.click()
        qtbot.waitUntil(lambda: questions == ["Undo everything this batch wrote"], timeout=15000)
        qtbot.waitUntil(
            lambda: not controller._batch_runner.busy and not controller.batch_undo.running,
            timeout=30000,
        )

        assert server.operations == [
            "review.stopped_batch_undo.preview",
            "review.stopped_batch_undo.execute",
        ]
        assert server.timeouts == [900.0]
        assert _originals(selections) == before
        assert controller.batch_undo.job.state == "finished"
    finally:
        window.close()
        lease.stop()
        holder.stop()


def test_while_another_window_writes_the_button_says_why_before_anything_is_asked(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _library(tmp_path, "other-window", 3)
    database = service.paths.database_path
    try:
        _stopped_apply_row(service, selections, monkeypatch, failing=2)
    finally:
        service.close()
    window, holder, lease, _engine = _read_only_window(qtbot, database, other=DESKTOP_WRITER_KIND)
    try:
        button = _batch_button(qtbot, window)

        # 0.9.7 (part W): a control held back only because this window is read-only stays
        # clickable and its tooltip says why. Its click explains who writes in one box
        # (another window: one OK button, no switch offered) and nothing starts.
        assert button.isEnabled()
        assert "Close the other window or work there." in button.toolTip()
        assert "Take over writing" not in button.toolTip()
        asked: list[Any] = []

        def ask(_parent: object, question: Any, answered: Any) -> None:
            asked.append(question)
            answered(None)

        window.writer_lease_controller.write_access_dialogs = SimpleNamespace(ask=ask)
        button.click()
        QApplication.processEvents()

        assert len(asked) == 1
        assert not asked[0].can_switch
        assert "Another BeatNeat window" in asked[0].text
    finally:
        window.close()
        lease.stop()
        holder.stop()


@pytest.mark.parametrize("server_state", ["ready", "older", "checking", "write_now"])
def test_activity_repair_undo_follows_one_run_with_the_exact_receipt(
    monkeypatch: pytest.MonkeyPatch, server_state: str
) -> None:
    direct_calls: list[tuple[str, dict[str, Any]]] = []
    run_calls: list[tuple[str, dict[str, Any]]] = []

    class Server:
        def call(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
            direct_calls.append((operation, arguments))
            return {}

        def run_operation(
            self,
            operation: str,
            arguments: dict[str, Any],
            *,
            progress: Any,
            reconnect_while: Any,
            identified_review: bool,
        ) -> dict[str, Any]:
            assert identified_review and reconnect_while()
            progress(0, 1, "Restoring the original.")
            run_calls.append((operation, arguments))
            return {}

    holder = object()
    server = Server()

    def connect(*, expected_holder: object) -> Server:
        assert expected_holder is holder
        return server

    def local_service() -> None:
        pytest.fail("The desktop without the writer lease must delegate Undo.")

    update = "Update the background server."
    probes: list[bool] = []
    lease = SimpleNamespace(
        tool_server_holder=lambda: holder,
        connect_tool_server=connect,
        tool_server_connected=lambda: server_state != "checking",
        probe_tool_server=lambda: probes.append(True),
        _review_request_blocker=update if server_state == "older" else None,
        review_request_blocker=lambda: WriterLeaseController.review_request_blocker(lease),
    )
    window = SimpleNamespace(
        writer_lease_controller=lease,
        _create_ui_automation_service=local_service,
        _user_settings=SimpleNamespace(
            plex_enabled=False,
            media_server_navidrome=NavidromeConnection(
                enabled=server_state == "write_now",
                url="https://one.example.test",
            ),
        ),
    )
    progress_rows: list[tuple[int, int, str]] = []

    def run(_operation: str, work: Any) -> None:
        work(lambda done, total, note: progress_rows.append((done, total, note)))

    notices: list[str] = []
    controller = SimpleNamespace(
        _window=window,
        _closed=False,
        _undo_runner=SimpleNamespace(start=run),
        workspace=SimpleNamespace(show_notice=notices.append),
        update_undo_state=lambda: None,
        _batch_undo_blocked=lambda: "",
        _batch_undo_writer_blocker=lambda: (
            activity_wiring.ActivityController._batch_undo_writer_blocker(controller)
        ),
        _review_on_server=lambda *args: activity_wiring.ActivityController._review_on_server(
            controller, *args
        ),
    )

    def confirm(*_args: Any, **options: Any) -> bool:
        if server_state == "write_now":
            options["on_choice"](True)
        else:
            assert server_state == "ready", "Unsupported Undo was offered for confirmation"
            assert "on_choice" not in options
        return True

    monkeypatch.setattr(activity_wiring, "confirm_write", confirm)
    now = datetime.now(UTC)
    entry = ActivityEntry("synthetic", "write", (), "Review changes", "", now, now)
    chunk = ActivityChunk("receipt", 1, "review.undo", with_repairs=True)

    activity_wiring.ActivityController._undo_review_item(controller, entry, chunk)

    if server_state not in {"ready", "write_now"}:
        if server_state == "checking":
            assert probes == [True] and "Try Undo again" in notices[0]
        else:
            assert notices == [update]
        assert not run_calls and not direct_calls
        return
    assert direct_calls == []
    expected: dict[str, Any] = {"operation_id": "receipt", "with_repairs": True}
    if server_state == "write_now":
        expected["navidrome_write_now"] = True
    assert run_calls == [("review.undo", expected)]
    assert progress_rows == [(0, 1, "Restoring the original.")]
