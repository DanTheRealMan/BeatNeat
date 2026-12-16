"""0.8.9 (Activity and Tools): the Activity workspace.

One row per thing done (one Apply is one row), the filters and the search, a row's tracks and
journal, Undo through the window's existing path, Revoke, the interrupted-changes banner with the
existing recovery choices, the strip and Home opening Activity at the right row, local times in
the journal (the 0.8.4 audit's UTC mismatch), and teardown when the window closes. Synthetic
fixtures only.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from itertools import combinations
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QEvent, QObject
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QPushButton, QWidget
from tests.ui.lazy_pages import build_page

from beatneat.application.activity_feed import ActivityEntry, ActivityTrack
from beatneat.application.recovery_attention import (
    RecoveryAttention,
    RecoveryAttentionReport,
)
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.ui.action_icons import (
    ACTIVITY_GLYPH_SHAPES,
    ACTIVITY_GLYPH_STROKE,
    state_glyph_pixmap,
)
from beatneat.ui.activity_wiring import interrupted_summary, tool_undo_spec
from beatneat.ui.activity_workspace import (
    KIND_WORDS,
    ActivityCallbacks,
    ActivityRow,
    UndoState,
)
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


@pytest.fixture
def seeded(tmp_path: Path) -> UatSeedResult:
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v08x-activity-ui")


def _apply(seeded: UatSeedResult) -> str:
    service = AutomationService.open(seeded.app_paths)
    try:
        service.approve(seeded.source_path, seeded.candidate_id)
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        receipt = service.execute_review_apply(
            seeded.source_path,
            seeded.candidate_id,
            confirmation_id=str(preview["confirmation_id"]),
        )
    finally:
        service.close()
    return str(receipt["operation_id"])


def _window(qtbot: Any, seeded: UatSeedResult) -> MainWindow:
    factory = create_session_factory(create_database(seeded.app_paths.database_path))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window.resize(1440, 900)
    return window


def _open_activity(window: MainWindow) -> None:
    window.navigation.setCurrentRow(int(Workspace.ACTIVITY))
    QApplication.processEvents()


def test_one_apply_is_one_row_with_amber_undo_through_the_windows_own_path(
    qtbot: Any, seeded: UatSeedResult, monkeypatch: pytest.MonkeyPatch
) -> None:
    operation_id = _apply(seeded)
    window = _window(qtbot, seeded)
    try:
        _open_activity(window)
        workspace = window.activity_workspace
        assert window.workspace_stack.currentWidget() is workspace
        writes = [entry for entry in workspace.entries if entry.writes_files]
        assert [entry.title for entry in writes] == ["Wrote 1 track"]
        assert writes[0].operation_ids == (operation_id,)
        # The approval the Apply used right away is part of its row: no decision row.
        assert not [entry for entry in workspace.entries if entry.kind == "decision"]
        row = workspace.row(writes[0].key)
        assert row is not None
        undo = row.action_button
        assert undo is not None and undo.objectName() == "activityUndoButton"
        assert undo.property("kind") == "write" and undo.text() == "Undo…"
        # Undo goes through the window's existing Undo slot (and its one confirmation).
        calls: list[str] = []
        monkeypatch.setattr(
            window.review_apply_controller, "undo_last_file_changes", lambda: calls.append("file")
        )
        undo.click()
        assert calls == ["file"]
    finally:
        window.close()


def test_a_rows_tracks_and_journal_fold_open_on_demand(qtbot: Any, seeded: UatSeedResult) -> None:
    operation_id = _apply(seeded)
    window = _window(qtbot, seeded)
    try:
        _open_activity(window)
        workspace = window.activity_workspace
        entry = next(entry for entry in workspace.entries if entry.writes_files)
        row = workspace.row(entry.key)
        assert row is not None and not row.expanded
        row.set_expanded(True)
        events = FileTransactionEventStore(window._session_factory).load_transaction(operation_id)
        assert row.journal_button.text() == f"▸ Journal: {len(events)} verified steps"
        row.journal_button.setChecked(True)
        assert row.steps_box.isVisibleTo(row)
        tracks = [
            label.text()
            for label in row.tracks_box.parentWidget().findChildren(type(row.title_label))
            if label.objectName() == "activityTrack" and label.text()
        ]
        assert tracks and "tags written" in tracks[0]
        # "Open all journal entries" opens the journal at the file transactions tab.
        link = next(
            button
            for button in row.findChildren(QPushButton)
            if button.objectName() == "activityOpenJournalButton"
        )
        link.click()
        assert workspace.journal_shown
        assert window.history_controller.history_tabs.currentIndex() == 2
        workspace.show_feed()
    finally:
        window.close()


def test_the_journal_shows_local_times_never_utc(qtbot: Any, seeded: UatSeedResult) -> None:
    operation_id = _apply(seeded)
    window = _window(qtbot, seeded)
    try:
        _open_activity(window)
        window.activity_workspace.show_journal()
        model = window.history_controller.file_transaction_model
        assert model.rowCount() > 0
        events = FileTransactionEventStore(window._session_factory).load_transaction(operation_id)
        newest = max(event.occurred_at for event in events)
        aware = newest if newest.tzinfo is not None else newest.replace(tzinfo=UTC)
        shown = {model.item(row, 1).text() for row in range(model.rowCount())}
        # 0.8.37 (part RD2, V-13): the Windows short date and time, local time, as Activity.
        from beatneat.ui.journal_time import journal_time_text

        assert journal_time_text(aware) in shown
        for table in (
            window.history_controller.file_transaction_model,
            window.history_controller.review_history_model,
            window.history_controller.operation_history_model,
        ):
            for row in range(table.rowCount()):
                for column in range(table.columnCount()):
                    item = table.item(row, column)
                    assert item is None or "UTC" not in item.text()
        # The former drawer's table is the journal's Recent jobs tab, also in local time.
        assert window.history_controller.history_tabs.tabText(7) == "Recent jobs"
        assert window.job_surface_controller.job_table.window() is window
    finally:
        window.close()


def test_filters_and_search_narrow_the_rows(qtbot: Any, seeded: UatSeedResult) -> None:
    _apply(seeded)
    window = _window(qtbot, seeded)
    try:
        _open_activity(window)
        workspace = window.activity_workspace
        everything = workspace.visible_entries()
        assert everything
        workspace.filters.buttons["scans"].click()
        assert all("scans" in entry.filters for entry in workspace.visible_entries())
        workspace.filters.buttons["file_changes"].click()
        assert [entry.title for entry in workspace.visible_entries()] == ["Wrote 1 track"]
        workspace.filters.buttons["everything"].click()
        workspace.search.setText("no such words anywhere")
        assert workspace.visible_entries() == []
        assert workspace.findChild(type(workspace.status_label), "activityEmpty") is not None
        workspace.search.setText("synthetic verified")
        assert [entry.title for entry in workspace.visible_entries()] == ["Wrote 1 track"]
    finally:
        window.close()


def test_revoke_withdraws_approvals_not_applied_yet(qtbot: Any, seeded: UatSeedResult) -> None:
    service = AutomationService.open(seeded.app_paths)
    try:
        service.approve(seeded.source_path, seeded.candidate_id)
    finally:
        service.close()
    window = _window(qtbot, seeded)
    try:
        _open_activity(window)
        workspace = window.activity_workspace
        decision = next(entry for entry in workspace.entries if entry.kind == "decision")
        assert decision.title == "Approved 1 proposal"
        row = workspace.row(decision.key)
        assert row is not None and row.action_button is not None
        assert row.action_button.objectName() == "activityRevokeButton"
        assert row.action_button.property("kind") != "write"  # no file changes: not amber
        row.action_button.click()
        assert "Revoked 1 approval" in workspace.status_label.text()
        refreshed = next(entry for entry in workspace.entries if entry.kind == "decision")
        assert refreshed.revoke_paths == ()
    finally:
        window.close()


def _report() -> RecoveryAttentionReport:
    item = RecoveryAttention(
        category="file",
        transaction_kind="file_apply",
        operation_id="a" * 32,
        event_type="FILESYSTEM_COMMITTED",
        stage="Inventory projection blocked",
        occurred_at=datetime(2026, 11, 9, 9, 0, tzinfo=UTC),
        path="M:\\Music\\The Copper Foxes\\Gravel Hymn.mp3",
        detail="The verified file write is durable; the Library has not recorded it yet.",
        severity="attention",
        affected_paths=("M:\\Music\\The Copper Foxes\\Gravel Hymn.mp3",),
        resolution_options=("reconcile_inventory", "open_in_review"),
    )
    return RecoveryAttentionReport(items=(item,))


def test_an_interrupted_change_comes_first_with_the_existing_recovery_choices(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    try:
        report = _report()
        summary = interrupted_summary(report)
        assert summary is not None
        assert summary.sentence == "1 change was interrupted and needs your choice."
        assert "“Gravel Hymn.mp3” was in the middle of a tag or path change" in summary.detail
        window.activity_controller.set_recovery(report)
        workspace = window.activity_workspace
        assert workspace.interrupted_banner.isVisibleTo(workspace)
        settled: list[tuple[str, ...]] = []
        reviewed: list[object] = []
        monkeypatch.setattr(
            window.history_controller, "_reconcile_recovery_attention", settled.append
        )
        monkeypatch.setattr(
            window.history_controller, "_open_recovery_items_in_review", reviewed.append
        )
        workspace.settle_button.click()
        workspace.review_button.click()
        assert settled == [("a" * 32,)]
        assert reviewed == [report.items]
        details = workspace.findChild(QPushButton, "activityInterruptedDetailsButton")
        details.click()
        assert window.workspace_stack.currentWidget() is workspace and workspace.journal_shown
        assert (
            window.history_controller.history_tabs.currentWidget()
            is window.history_controller.history_workspace.recovery_attention_tab
        )
        window.activity_controller.set_recovery(RecoveryAttentionReport())
        assert not workspace.interrupted_banner.isVisibleTo(workspace)
    finally:
        window.close()


def test_the_strip_and_home_open_activity_at_the_right_row(
    qtbot: Any, seeded: UatSeedResult
) -> None:
    operation_id = _apply(seeded)
    window = _window(qtbot, seeded)
    try:
        window.job_surface_controller.activity_strip_button.click()
        assert window.workspace_stack.currentWidget() is window.activity_workspace
        newest = window.activity_workspace.entries[0]
        row = window.activity_workspace.row(newest.key)
        assert row is not None and row.expanded
        window.navigation.setCurrentRow(int(Workspace.HOME))
        window.shell.refresh_home()
        QApplication.processEvents()
        view = next(
            button
            for button in window.home_workspace.findChildren(QPushButton)
            if button.objectName() == "homeChangeViewButton"
        )
        view.click()
        assert window.workspace_stack.currentWidget() is window.activity_workspace
        entry = next(
            e for e in window.activity_workspace.entries if operation_id in e.operation_ids
        )
        focused = window.activity_workspace.row(entry.key)
        assert focused is not None and focused.expanded
        assert window.home_workspace.all_history_button.text() == "All activity"
    finally:
        window.close()


def test_a_tool_writes_undo_asks_once_through_the_structured_confirmation(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    try:
        now = datetime.now(UTC)
        entry = ActivityEntry(
            key="bulk:" + "b" * 32,
            kind="tool",
            filters=("file_changes", "tools"),
            title="Repaired credits in 2 files",
            detail="Credits tool · 2 files tagged · backups verified",
            at=now,
            first_at=now,
            journal="bulk",
            operation_ids=("b" * 32,),
            count=2,
            writes_files=True,
            source="credits",
            undo_operation="library.credits.repair.undo",
            undo_operation_id="b" * 32,
            tracks=(ActivityTrack("Gravel Hymn", "tags written"),),
        )
        assert window.activity_controller.can_undo(entry)
        spec = tool_undo_spec(entry)
        assert spec.title == "Undo: Repaired credits in 2 files"
        assert spec.button_label == "Undo 2 files" and spec.kind == "write"
        questions: list[str] = []

        def answer_no(*args: Any, **_kwargs: Any) -> QMessageBox.StandardButton:
            questions.append(str(args[1]))
            return QMessageBox.StandardButton.No

        monkeypatch.setattr(QMessageBox, "question", answer_no)
        invoked: list[str] = []
        monkeypatch.setattr(
            window, "_create_ui_automation_service", lambda: invoked.append("service")
        )
        window.activity_controller.undo(entry)
        assert questions == ["Undo: Repaired credits in 2 files"]
        assert invoked == []  # cancelled: nothing ran
        assert "cancelled" in window.activity_workspace.status_label.text()
    finally:
        window.close()


def test_closing_the_window_stops_activity_and_tools(qtbot: Any, tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory, defer_startup_work=True)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    build_page(window, Workspace.TOOLS)  # 0.8.x: built when it is first opened
    window.activity_controller.refresh()
    window.tools_workspace.refresh_states()
    window.close()
    assert window.activity_controller._closed
    assert window.tools_workspace._closed and window.tools_workspace.run_page._closed
    # A late refresh after closing starts nothing.
    window.activity_controller.refresh()
    window.tools_workspace.refresh_states()
    assert not window.activity_controller._feed_wanted
    assert not window.tools_workspace._states_wanted


def _glyph_mask(shape: str) -> set[tuple[int, int]]:
    image = state_glyph_pixmap(shape, QColor("#000000"), 24, stroke=ACTIVITY_GLYPH_STROKE).toImage()
    return {
        (x, y)
        for y in range(image.height())
        for x in range(image.width())
        if image.pixelColor(x, y).alpha() > 128
    }


def test_each_kind_has_its_own_painted_glyph_distinct_without_colour(qtbot: Any) -> None:
    kinds = ("write", "decision", "read", "duplicates", "plex", "tool", "stopped")
    assert set(ACTIVITY_GLYPH_SHAPES) == set(kinds) == set(KIND_WORDS)
    expected = {
        "write": "pencil",
        "decision": "check",
        "read": "cycle",
        "duplicates": "copies",
        "plex": "chevron",
        "tool": "wrench",
        "stopped": "warning",
    }
    assert expected == ACTIVITY_GLYPH_SHAPES
    # Every shape paints, and any two differ in shape alone (drawn in one colour).
    masks = {kind: _glyph_mask(shape) for kind, shape in expected.items()}
    assert all(len(mask) > 40 for mask in masks.values())
    for first, second in combinations(kinds, 2):
        union = masks[first] | masks[second]
        differing = masks[first] ^ masks[second]
        assert len(differing) > 0.3 * len(union), (first, second)
    # A row's glyph is painted, never a letter; its word is for screen readers and the tooltip.
    callbacks = ActivityCallbacks(
        refresh=lambda: None,
        undo=lambda _entry: None,
        revoke=lambda _entry: None,
        resume_scan=lambda _entry: None,
        load_detail=lambda _entry: None,
        open_journal=lambda _tab: None,
        settle_interrupted=lambda: None,
        open_interrupted_in_review=lambda: None,
    )
    now = datetime.now(UTC)
    for kind in kinds:
        entry = ActivityEntry(
            key=f"sample:{kind}",
            kind=kind,  # type: ignore[arg-type]
            filters=("everything",),
            title=f"A {kind} row",
            detail="",
            at=now,
            first_at=now,
            writes_files=kind == "write",
        )
        row = ActivityRow(entry, callbacks, UndoState(lambda _entry: False))
        qtbot.addWidget(row)
        glyph = row.glyph
        assert glyph.objectName() == "activityGlyph"
        assert glyph.text() == ""
        assert glyph.property("glyphShape") == expected[kind]
        assert glyph.property("writes") is (kind == "write")
        assert glyph.accessibleName() == KIND_WORDS[kind]
        row.resize(600, 80)
        assert not row.grab().isNull()


def _many_outcomes(path: Path, count: int) -> tuple[Any, list[str]]:
    """A database with ``count`` Plex sync outcomes, a minute apart, newest last; the oldest's
    message holds a word no other has."""

    factory = create_session_factory(create_database(path))
    store = WorkflowActivityEventStore(factory)  # type: ignore[arg-type]
    start = datetime(2026, 11, 1, tzinfo=UTC)
    operations: list[str] = []
    for index in range(count):
        operation = f"{index + 1:032x}"
        operations.append(operation)
        store.append(
            operation_kind="plex_sync",
            event_type="COMPLETED",
            source_path=r"M:\Music",
            message="Plex sync completed for Zanzibar." if index == 0 else "Plex sync completed.",
            operation_id=operation,
            occurred_at=start + timedelta(minutes=index),
        )
    return factory, operations


def test_activity_reads_the_requested_counted_page_and_remembers_size(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QComboBox, QLabel, QToolButton

    from beatneat.ui import activity_wiring

    factory, operations = _many_outcomes(tmp_path / "inventory.sqlite3", 450)
    reads: list[tuple[str, str | None, int, int]] = []
    original = activity_wiring.read_activity

    def recording(*args: Any, **kwargs: Any) -> Any:
        reads.append(
            (kwargs["activity_filter"], kwargs["query"], kwargs["limit"], kwargs.get("offset", 0))
        )
        return original(*args, **kwargs)

    monkeypatch.setattr(activity_wiring, "read_activity", recording)
    window = MainWindow(factory)
    qtbot.addWidget(window)
    try:
        _open_activity(window)
        workspace = window.activity_workspace
        assert reads[-1] == ("everything", None, 250, 0)
        assert len(workspace.entries) == 250
        assert len(workspace.visible_entries()) == 250
        assert workspace.visible_entries()[0].operation_ids == (operations[-1],)
        pager = workspace.pager
        status = pager.findChild(QLabel, "pageControlsStatus")
        assert status.text() == "Page 1 of 2"
        reads_before = len(reads)
        pager.findChild(QToolButton, "pageControlsNext").click()
        assert status.text() == "Page 2 of 2"
        assert workspace.visible_entries()[-1].operation_ids == (operations[0],)
        assert len(reads) == reads_before + 1
        assert reads[-1] == ("everything", None, 250, 250)
        assert len(workspace.entries) == 200

        picker = pager.findChild(QComboBox)
        picker.setCurrentIndex(picker.findData(50))
        assert status.text() == "Page 1 of 9"
        workspace.filters.buttons["plex"].click()
        assert reads[-1] == ("plex", None, 50, 0)
        assert len(workspace.visible_entries()) == 50
        workspace.filters.buttons["scans"].click()
        assert reads[-1] == ("scans", None, 50, 0)
        assert workspace.entries == ()
        workspace.filters.buttons["everything"].click()
        workspace.search.setText("zanzibar")
        qtbot.waitUntil(lambda: reads[-1] == ("everything", "zanzibar", 50, 0), timeout=3000)
        assert [entry.operation_ids for entry in workspace.visible_entries()] == [(operations[0],)]

        reopened = MainWindow(factory)
        qtbot.addWidget(reopened)
        _open_activity(reopened)
        assert len(reopened.activity_workspace.visible_entries()) == 50
    finally:
        window.close()


def test_opening_a_row_past_the_first_page_jumps_to_its_page(qtbot: Any, tmp_path: Path) -> None:
    factory, operations = _many_outcomes(tmp_path / "inventory.sqlite3", 450)
    window = MainWindow(factory)
    qtbot.addWidget(window)
    try:
        _open_activity(window)
        workspace = window.activity_workspace
        workspace.filters.buttons["scans"].click()
        # Home's View (or the strip) names an operation older than the first page.
        window.activity_controller.focus_operation(operations[100])
        assert workspace.read_spec() == ("everything", None, 250, 250)
        row = workspace.row(f"workflow:{operations[100]}")
        assert row is not None and row.expanded
    finally:
        window.close()


class _WindowShows(QObject):
    """Records every widget shown as a window of its own (no parent) while installed."""

    def __init__(self) -> None:
        super().__init__()
        self.shown: list[str] = []

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Show and isinstance(watched, QWidget) and watched.isWindow():
            self.shown.append(f"{type(watched).__name__} {watched.objectName()}")
        return False


def test_building_activity_rows_never_flashes_a_window_of_its_own(qtbot: Any) -> None:
    """0.8.x: a row's Journal fold (and the "One step" line of a workflow row's details) was made
    visible before it had a parent, so on Windows every such row flashed a small window of its
    own while Activity built its page (seen on a large library)."""

    callbacks = ActivityCallbacks(
        refresh=lambda: None,
        undo=lambda _entry: None,
        revoke=lambda _entry: None,
        resume_scan=lambda _entry: None,
        load_detail=lambda _entry: None,
        open_journal=lambda _tab: None,
        settle_interrupted=lambda: None,
        open_interrupted_in_review=lambda: None,
    )
    now = datetime.now(UTC)
    recorder = _WindowShows()
    application = QApplication.instance()
    assert application is not None
    application.installEventFilter(recorder)
    try:
        rows = []
        for journal in ("file", "bulk", "artwork", "filename", "recovery", "workflow", "decisions"):
            entry = ActivityEntry(
                key=f"sample:{journal}",
                kind="write" if journal != "decisions" else "decision",
                filters=("everything",),
                title=f"A {journal} row",
                detail="",
                at=now,
                first_at=now,
                writes_files=journal != "decisions",
                journal=journal,
            )
            row = ActivityRow(entry, callbacks, UndoState(lambda _entry: False))
            qtbot.addWidget(row)
            row._show_tracks([])
            rows.append(row)
        QApplication.processEvents()
    finally:
        application.removeEventFilter(recorder)
    assert recorder.shown == []
    workflow_row = rows[5]
    assert any(
        label.text() == "One step: this row is the whole record."
        for label in workflow_row.findChildren(QLabel, "activityTrack")
    )


def test_activity_page_failure_restores_the_visible_page_and_navigation(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui.activity_workspace import ActivityWorkspace

    requested: list[bool] = []

    def noop(*_args: object) -> None:
        pass

    workspace = ActivityWorkspace(
        QWidget(),
        ActivityCallbacks(
            refresh=lambda: requested.append(True),
            undo=noop,
            revoke=noop,
            resume_scan=noop,
            load_detail=noop,
            open_journal=noop,
            settle_interrupted=noop,
            open_interrupted_in_review=noop,
        ),
    )
    qtbot.addWidget(workspace)
    workspace.set_page_size(25)
    workspace.set_feed((), datetime.now(UTC), total_rows=151, offset=50, truncated=True)
    assert workspace.pager.isEnabled()
    assert "All journal entries" in workspace.status_label.text()
    workspace.set_list_layout_save_failed(True)
    assert "Could not save list layouts" in workspace.status_label.text()
    workspace.set_list_layout_save_failed(False)
    assert "151 matching" in workspace.status_label.text()
    workspace.pager.page_requested.emit(3)
    assert requested and not workspace.pager.isEnabled()
    assert workspace.read_spec()[3] == 75
    workspace.page_read_failed("Synthetic database read failure")
    assert workspace.pager.isEnabled()
    assert workspace.read_spec()[3] == 50
    assert "Activity could not be read" in workspace.status_label.text()
    assert "Synthetic database read failure" in workspace.status_label.toolTip()
