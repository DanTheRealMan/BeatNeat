"""0.8.37 (part LE): desktop clarity.

- The Activity journal's cover, rename and operations tables are read again off the GUI thread
  after a cover write, a rename or a recorded workflow (they were read on it).
- Everything here is synthetic: temporary databases, fakes that record the thread a read ran on.
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QTimer
from PySide6.QtWidgets import QComboBox, QToolButton, QWidget

from beatneat.config import UserSettings
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.filename_rename_repository import FilenameRenameEventStore
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.ui.duplicate_swaps_dialog import DuplicateSwapsDialog
from beatneat.ui.main_window import MainWindow
from beatneat.ui.shell_wiring import ShellWiring
from beatneat.ui.unreadable_files_dialog import UnreadableFilesDialog

_WAIT_MS = 30_000
_MAIN = threading.main_thread()


def _window(qtbot: object, tmp_path: Path, *, defer: bool = True, **settings: object) -> MainWindow:
    tmp_path.mkdir(parents=True, exist_ok=True)
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(
        factory,
        user_settings=UserSettings(**settings),  # type: ignore[arg-type]
        defer_startup_work=defer,
    )
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    return window


def _settle_history(qtbot: object, window: MainWindow) -> None:
    controller = window.history_controller
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: not controller._history_runner.busy and not controller._history_parts_wanted,
        timeout=_WAIT_MS,
    )


@pytest.fixture
def tool_shell(qtbot: object) -> ShellWiring:
    class ToolWindow(QWidget):
        _user_settings = UserSettings()

    class ToolShell(ShellWiring):
        def __init__(self, window: QWidget) -> None:
            QObject.__init__(self, window)
            self._window = window
            self._swaps_dialog = None
            self._unreadable_dialog = None

        def mark_home_stale(self) -> None:
            pass

    window = ToolWindow()
    qtbot.addWidget(window)
    return ToolShell(window)


@pytest.mark.parametrize(
    ("dialog_type", "open_name", "dialog_attr"),
    [
        (DuplicateSwapsDialog, "open_duplicate_swaps", "_swaps_dialog"),
        (UnreadableFilesDialog, "open_unreadable_files", "_unreadable_dialog"),
    ],
)
def test_repeated_close_releases_tool_dialogs(
    tool_shell: ShellWiring,
    monkeypatch: pytest.MonkeyPatch,
    dialog_type: type,
    open_name: str,
    dialog_attr: str,
) -> None:
    monkeypatch.setattr(dialog_type, "refresh", lambda _dialog: None)
    for _ in range(50):
        getattr(tool_shell, open_name)()
        getattr(tool_shell, dialog_attr).close()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    assert tool_shell.parent().findChildren(dialog_type) == []


def test_reopening_a_hidden_tool_does_not_duplicate_an_active_worker(
    qtbot: object, tool_shell: ShellWiring, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(UnreadableFilesDialog, "refresh", lambda _dialog: None)
    tool_shell.open_unreadable_files()
    dialog = tool_shell._unreadable_dialog
    finish = threading.Event()
    assert dialog._start("list", lambda _progress: finish.wait(30) and {"items": []})
    try:
        dialog.close()
        tool_shell.open_unreadable_files()
        assert tool_shell._unreadable_dialog is dialog
        assert dialog.isVisible()
    finally:
        finish.set()
    qtbot.waitUntil(lambda: not dialog._runner.busy, timeout=_WAIT_MS)
    dialog.close()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert tool_shell.parent().findChildren(UnreadableFilesDialog) == []


# ---- AUTO-4: the three journal tables off the GUI thread --------------------------------------


@pytest.mark.parametrize(
    ("store", "method", "reload", "part"),
    [
        (
            ArtworkTransactionEventStore,
            "list_recent",
            "reload_artwork_transaction_history",
            "artwork",
        ),
        (
            FilenameRenameEventStore,
            "list_recent",
            "reload_filename_transaction_history",
            "filenames",
        ),
        (WorkflowActivityEventStore, "list_recent", "reload_operation_history", "operations"),
    ],
)
def test_a_journal_table_after_an_action_is_read_off_the_gui_thread(
    qtbot: object,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    store: type,
    method: str,
    reload: str,
    part: str,
) -> None:
    window = _window(qtbot, tmp_path)
    _settle_history(qtbot, window)
    controller = window.history_controller
    rendered_before = controller._history_renders[part]
    requested_before = controller._history_requests[part]
    read_started = threading.Event()
    release_read = threading.Event()
    gui_turn = threading.Event()
    threads: list[threading.Thread] = []
    real = getattr(store, method)

    def recording(self: object, *args: object, **kwargs: object) -> object:
        thread = threading.current_thread()
        threads.append(thread)
        read_started.set()
        if thread is not _MAIN and not release_read.wait(2 * _WAIT_MS / 1_000):
            raise TimeoutError("the test did not release the journal read")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(store, method, recording)

    try:
        getattr(controller, reload)()
        assert controller._history_requests[part] > requested_before
        qtbot.waitUntil(read_started.is_set, timeout=_WAIT_MS)  # type: ignore[attr-defined]
        assert _MAIN not in threads
        assert controller._history_runner.busy
        QTimer.singleShot(0, gui_turn.set)
        qtbot.waitUntil(gui_turn.is_set, timeout=_WAIT_MS)  # type: ignore[attr-defined]
        assert controller._history_renders[part] == rendered_before
    finally:
        release_read.set()

    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: controller._history_renders[part] > rendered_before,
        timeout=_WAIT_MS,
    )
    _settle_history(qtbot, window)
    assert _MAIN not in threads


def test_the_synchronous_window_still_reads_the_tables_at_once(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _window(qtbot, tmp_path, defer=False)
    calls: list[threading.Thread] = []
    real = ArtworkTransactionEventStore.list_recent

    def recording(self: ArtworkTransactionEventStore, **kwargs: object) -> object:
        calls.append(threading.current_thread())
        return real(self, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(ArtworkTransactionEventStore, "list_recent", recording)

    window.history_controller.reload_artwork_transaction_history()

    assert calls == [_MAIN]
    assert (
        window.history_controller.artwork_transaction_status.text()
        == "No artwork transactions recorded"
    )


# ---- REV-3: decisions that no longer fit join the stale group without a reconcile -------------


class _Decisions:
    """``list_reviewer_decisions`` over a fixed list (newest first within each status)."""

    def __init__(self, items: list[dict[str, object]]) -> None:
        self.items = items

    def list_reviewer_decisions(
        self, *, kinds: object, statuses: list[str], limit: int, offset: int
    ) -> dict[str, object]:
        matching = [item for item in self.items if item["status"] in statuses]
        return {"items": matching[offset : offset + limit], "total": len(matching)}


def _decision(identifier: str, kind: str, status: str, fit: str | None) -> dict[str, object]:
    return {
        "id": identifier,
        "kind": kind,
        "status": status,
        "fit": fit,
        "path": rf"M:\Music\Artist\Album\{identifier} Title.mp3",
        "decided_at": "2026-11-20T10:00:00+00:00",
        "note": "",
    }


def test_a_decision_that_no_longer_fits_is_listed_with_the_stale_ones(
    qtbot: object,
) -> None:
    from beatneat.ui.reviewer_decisions import ReviewerDecisionsView, no_longer_fitting_first

    items = [
        _decision("01", "keep", "stale", None),
        _decision("02", "hold", "active", "fits"),
        _decision("03", "candidate", "active", "stale"),
        _decision("04", "reject", "active", "fits"),
        _decision("05", "values", "active", "stale"),
    ]
    assert no_longer_fitting_first(items) == [0, 2, 4, 1, 3]
    fitting = [_decision(str(number), "hold", "active", "fits") for number in range(6, 28)]
    service = _Decisions([*items[:3], *fitting, *items[3:]])
    view = ReviewerDecisionsView(lambda: service)
    qtbot.addWidget(view)  # type: ignore[attr-defined]

    def shown() -> list[object]:
        return [
            item["id"]
            for row in range(view.model.rowCount())
            if (item := view._item_at(row)) is not None
        ]

    view.load()
    qtbot.waitUntil(lambda: view.loaded and not view.busy, timeout=_WAIT_MS)  # type: ignore[attr-defined]
    size = view.pager.findChild(QComboBox, "pageControlsRowsPerPage")
    assert size is not None
    size.setCurrentIndex(size.findData(25))
    qtbot.waitUntil(lambda: not view.busy and view.model.rowCount() == 25, timeout=_WAIT_MS)  # type: ignore[attr-defined]
    # The stored stale decision and the active one with a stale fit come first on the page.
    assert shown() == ["01", "03", "02", *(item["id"] for item in fitting)]
    assert view.model.index(1, 3).data() == "No longer fits"
    assert "2 stale or no longer fitting" in view.status_label.text()

    next_page = view.pager.findChild(QToolButton, "pageControlsNext")
    assert next_page is not None and next_page.isEnabled()
    next_page.click()
    qtbot.waitUntil(lambda: not view.busy and view.model.rowCount() == 2, timeout=_WAIT_MS)  # type: ignore[attr-defined]
    assert shown() == ["05", "04"]


# ---- design decision 5A: Past removals to review says when it is empty --------------------------


class _NoSwaps:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def duplicates_reaudit_proposals(self, **_kwargs: object) -> dict[str, object]:
        self.calls.append("list")
        return {"proposals": [], "counts": {}}

    def propose_duplicates_reaudit(self, **_kwargs: object) -> dict[str, object]:
        self.calls.append("propose")
        return {"actionable": 0, "recorded": {"new": 0}}


def test_past_removals_to_review_shows_the_empty_state_with_find_swaps(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui import duplicate_swaps_flow as flow
    from beatneat.ui.duplicate_swaps_dialog import DuplicateSwapsDialog

    window = _window(qtbot, tmp_path, defer=False)
    service = _NoSwaps()
    monkeypatch.setattr(window, "_create_ui_automation_service", lambda: service)
    dialog = DuplicateSwapsDialog(window)
    qtbot.addWidget(dialog)  # type: ignore[attr-defined]
    dialog.show()
    # Nothing is said before the first list is read.
    assert not dialog.empty_state.showing()

    dialog.refresh()
    qtbot.waitUntil(dialog.empty_state.showing, timeout=_WAIT_MS)  # type: ignore[attr-defined]
    state = dialog.empty_state.state
    assert state.message() == flow.empty_text("Waiting for review")
    assert state.message().startswith("No suggested changes are waiting for review.")
    assert state.action.isVisibleTo(dialog) and state.action.text() == "Compare again"

    dialog.filter.setCurrentIndex(dialog.filter.findText("Approved"))
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: dialog.empty_state.state.message() == flow.empty_text("Approved"),
        timeout=_WAIT_MS,
    )
    qtbot.waitUntil(lambda: not dialog._runner.busy, timeout=_WAIT_MS)  # type: ignore[attr-defined]
    state.action.click()
    qtbot.waitUntil(lambda: "propose" in service.calls, timeout=_WAIT_MS)  # type: ignore[attr-defined]
    dialog.shutdown()


# ---- AUTO-7: a setting's Help opens its own entry ---------------------------------------------


def test_a_settings_help_opens_the_guide_at_its_own_entry(qtbot: object, tmp_path: Path) -> None:
    from PySide6.QtCore import Qt

    from beatneat.ui.documentation_model import setting_anchor
    from beatneat.ui.navigation_map import Workspace
    from beatneat.ui.setting_info import SETTING_FIELDS_PROPERTY

    window = _window(qtbot, tmp_path, defer=False)
    window.settings_workspace.install_info_buttons()
    button = next(
        button
        for button in window.settings_workspace.setting_info_buttons
        if "plex_sync_mode" in button.property(SETTING_FIELDS_PROPERTY)
    )
    window.show()
    button.click()
    # 0.8.58: the footer's Open the full guide opens the setting's own entry.
    window.help_panel.full_guide_button.click()

    assert window.current_workspace() == Workspace.DOCUMENTATION
    docs = window.documentation_workspace
    current = docs.contents.currentItem()
    assert current is not None
    assert current.data(0, Qt.ItemDataRole.UserRole) == "settings-details/plex"
    group = docs._collapsibles["settings-details/plex"]
    assert group.expanded
    anchor = setting_anchor("plex", "plex_sync_mode")
    paragraph = next(
        widget
        for widget, _lines in group._labels
        if widget.property("documentationAnchor") == anchor
    )
    assert paragraph.isVisibleTo(docs)
    # The view starts at the setting's own paragraph, not at the group's heading, and stays
    # there while the guide lays out the paragraphs above it.
    assert docs._held is paragraph
    qtbot.waitUntil(lambda: docs._held is None, timeout=_WAIT_MS)  # type: ignore[attr-defined]
    top = paragraph.mapTo(docs._content, paragraph.rect().topLeft()).y()
    heading = docs._section_widgets["settings-details/plex"]
    heading_top = heading.mapTo(docs._content, heading.rect().topLeft()).y()
    bar = docs.content_scroll.verticalScrollBar()
    assert top > heading_top
    assert abs(bar.value() - min(bar.maximum(), top - 8)) <= 2


def test_an_unknown_setting_entry_opens_the_overview(qtbot: object, tmp_path: Path) -> None:
    from beatneat.ui.documentation_workspace import _setting_group_anchor

    assert _setting_group_anchor("settings-details/plex/plex_sync_mode") == "settings-details/plex"
    assert _setting_group_anchor("settings-details/plex") is None
    assert _setting_group_anchor("settings-details/nonexistent/field") is None
    assert _setting_group_anchor("overview") is None


# ---- AUTO-5: the recovery folder's last measurement on Home's Library health -------------------


def test_home_shows_the_recovery_folders_last_measurement_with_its_age(
    qtbot: object, tmp_path: Path
) -> None:
    import time

    from PySide6.QtWidgets import QApplication

    from beatneat.application.recovery_capacity import (
        RecoveryUsageMeasurement,
        clear_recovery_usage_cache,
        measure_recovery_usage,
        recovery_root_key,
    )
    from beatneat.ui.navigation_map import Workspace

    clear_recovery_usage_cache()
    recovery = tmp_path / "Recovery"
    (recovery / "op").mkdir(parents=True)
    for index in range(3):
        (recovery / "op" / f"{index:02d} Title.mp3").write_bytes(b"x" * 512)
    window = _window(qtbot, tmp_path / "app", defer=False)
    panel = window.home_workspace.health_panel
    controls = window.backup_controls
    try:
        # No backup directory: no line and no chip.
        window.shell.show_recovery_line()
        assert panel.recovery_line.isHidden() and panel.recovery_chip.isHidden()

        # 0.8.59: the recovery folder sits under All good, a chip until the details unfold;
        # grey before it has been measured.
        window._user_settings = window._user_settings.model_copy(
            update={"backup_directory": str(recovery)}
        )
        window.shell.show_recovery_line()
        assert not panel.recovery_chip.isHidden()
        assert panel.recovery_chip.property("state") == "unknown"
        assert panel.recovery_line.text() == "Recovery folder: not measured yet"

        # The last walk any check made (no I/O for Home): files, size and age.
        measure_recovery_usage(recovery)
        window.shell.show_recovery_line()
        assert panel.recovery_line.text() == (
            "Recovery folder: 3 files · 1.54 KB · measured just now"
        )
        assert panel.recovery_chip.property("state") == "ok"
        assert "3 files · 1.54 KB" in panel.recovery_chip.toolTip()

        # The Settings walk's measurement adds its disk's free share; an hour later it says so.
        finished = time.monotonic()
        controls._backup_usage_measurement = RecoveryUsageMeasurement(
            root_key=recovery_root_key(recovery),
            file_count=4,
            total_bytes=2048,
            disk_total_bytes=1000,
            disk_free_bytes=410,
            started_monotonic=finished - 5,
            finished_monotonic=finished,
        )
        assert controls.home_recovery_line(now=finished + 3_700) == (
            "Recovery folder: 4 files · 2.05 KB · 41% of its disk free · measured 1 h ago"
        )
        window.shell.show_recovery_line()
        assert panel.recovery_line.text().endswith("· measured just now")
        assert panel.recovery_line.accessibleName().endswith(". Open Settings")
        assert panel.recovery_chip.accessibleName().endswith(". Open Settings")

        # Open Settings: Backups and recovery at Current backup usage.
        window.show()
        panel.recovery_button.click()
        QApplication.processEvents()
        assert window.current_workspace() == Workspace.SETTINGS
        status = window.settings_workspace.find_control("backupUsageStatus")
        assert status is not None and status.isVisibleTo(window)
    finally:
        clear_recovery_usage_cache()


def test_age_words() -> None:
    from beatneat.ui.home_health import age_words

    assert [age_words(value) for value in (-1, 59, 60, 3599, 3600, 172_799, 172_800)] == [
        "just now",
        "just now",
        "1 min ago",
        "59 min ago",
        "1 h ago",
        "47 h ago",
        "2 days ago",
    ]


# ---- U-14: a Library removal of an earlier session is undone from Home and Activity -----------


def _removal(
    store: object,
    operation: str,
    path: str,
    destination: str,
    at: object,
) -> None:
    for event in ("STARTED", "COMPLETED"):
        store.append(  # type: ignore[attr-defined]
            operation_id=operation,
            transaction_kind="library_delete",
            event_type=event,
            source_path=path,
            message="Moved to recoverable storage",
            details={"path": path, "destination": destination, "size_bytes": 10},
            occurred_at=at,
        )


def test_an_earlier_sessions_removal_into_recovery_offers_undo(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, datetime, timedelta

    import beatneat.ui.library_delete_controller as delete_module
    from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore

    window = _window(qtbot, tmp_path, defer=False)
    store = DuplicateRecoveryEventStore(window._session_factory)
    managed, recycled, restored = "a" * 32, "b" * 32, "c" * 32
    paths = {
        managed: r"M:\Music\Artist\Album\01 Title.mp3",
        recycled: r"M:\Music\Artist\Album\02 Title.mp3",
        restored: r"M:\Music\Artist\Album\03 Title.mp3",
    }
    start = datetime.now(UTC) - timedelta(hours=3)
    # Each its own Home row (more than ten minutes apart), all before this session.
    _removal(store, restored, paths[restored], "managed_recovery", start)
    _removal(store, recycled, paths[recycled], "windows_recycle_bin", start + timedelta(minutes=30))
    _removal(store, managed, paths[managed], "managed_recovery", start + timedelta(minutes=60))
    for event in ("STARTED", "COMPLETED"):
        store.append(
            operation_id="d" * 32,
            transaction_kind="duplicate_restore",
            event_type=event,
            source_path=paths[restored],
            message="Restored",
            details={"parent_operation_id": restored},
            occurred_at=start + timedelta(minutes=5),
        )

    assert store.restorable_library_removals([managed, recycled, restored, "e" * 32]) == {
        managed: paths[managed]
    }

    controller = window.library_delete_controller
    controller._restorable.clear()  # what any earlier read found: Home's read finds it again
    assert not controller.can_restore((managed,))
    window.shell.refresh_home()
    changes = {change.operation_ids: change for change in window.home_workspace.overview.changes}
    # 0.9.10: a removal and its restore are one row, the restore.
    assert {(managed,), (recycled,), ("d" * 32,)} <= set(changes)
    assert (restored,) not in changes and changes[("d" * 32,)].is_undo
    assert controller.can_restore((managed,))
    assert window.shell.undo_route(changes[(recycled,)]) is None  # the Recycle Bin's own
    assert window.shell.undo_route(changes[("d" * 32,)]) is None  # restored already
    route = window.shell.undo_route(changes[(managed,)])
    assert route is not None

    calls: list[tuple[str, object]] = []

    class _Service:
        def preview_recovery_restore(self, *, operation_ids: list[str]) -> dict[str, object]:
            calls.append(("preview", tuple(operation_ids)))
            return {
                "confirmation_id": "preview-1",
                "restorable": [{"operation_id": managed, "path": paths[managed], "size_bytes": 10}],
            }

        def execute_recovery_restore(self, **options: object) -> dict[str, object]:
            calls.append(("execute", options["confirmation_id"]))
            for event in ("STARTED", "COMPLETED"):  # what the real restore journals
                store.append(
                    operation_id="f" * 32,
                    transaction_kind="duplicate_restore",
                    event_type=event,
                    source_path=paths[managed],
                    message="Restored",
                    details={"parent_operation_id": managed},
                )
            return {"restored": [{"operation_id": managed, "path": paths[managed]}], "failed": []}

    monkeypatch.setattr(window, "_automation_service_for_window", lambda: _Service())
    monkeypatch.setattr(delete_module, "confirm_write", lambda _parent, _spec, **_options: True)
    route()
    qtbot.waitUntil(lambda: ("execute", "preview-1") in calls, timeout=_WAIT_MS)  # type: ignore[attr-defined]
    qtbot.waitUntil(lambda: not controller.job.active(), timeout=_WAIT_MS)  # type: ignore[attr-defined]
    assert calls[0] == ("preview", (managed,))
    assert not controller.can_restore((managed,))

    # Activity's read finds them too (a window that never showed Home).
    other = _window(qtbot, tmp_path / "other", defer=False)
    other_store = DuplicateRecoveryEventStore(other._session_factory)
    _removal(other_store, managed, paths[managed], "managed_recovery", start)
    other.activity_controller.refresh()
    assert other.library_delete_controller.can_restore((managed,))


def test_history_restores_earlier_lookalike_batches_and_lists_recycled_files(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, datetime, timedelta

    from PySide6.QtWidgets import QPlainTextEdit, QPushButton

    from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
    from beatneat.ui.navigation_map import Workspace

    window = _window(qtbot, tmp_path, defer=False)
    store = DuplicateRecoveryEventStore(window._session_factory)
    older_batch, newer_batch = "a" * 32, "b" * 32
    older_managed, older_local, newer_managed = "c" * 32, "d" * 32, "e" * 32
    start = datetime.now(UTC) - timedelta(hours=3)
    records = (
        (older_managed, older_batch, "managed_recovery"),
        (newer_managed, newer_batch, "managed_recovery"),
        (older_local, older_batch, "windows_recycle_bin"),
    )
    paths = {operation: str(tmp_path / f"{operation[0]}.mp3") for operation, _, _ in records}
    for index, (operation, batch, destination) in enumerate(records):
        for event in ("STARTED", "COMPLETED"):
            store.append(
                operation_id=operation,
                transaction_kind="duplicate_remove",
                event_type=event,
                source_path=paths[operation],
                message="Moved to recoverable storage",
                details={
                    "path": paths[operation],
                    "destination": destination,
                    "size_bytes": 10,
                    "batch_operation_id": batch,
                },
                occurred_at=start + timedelta(minutes=index * 30),
            )

    restored: list[tuple[str, ...]] = []
    bin_opened: list[bool] = []

    def restore(operations: tuple[str, ...], *, duplicate_copies: bool = False) -> None:
        assert duplicate_copies
        restored.append(operations)

    monkeypatch.setattr(window.library_delete_controller, "undo_library_removal", restore)
    monkeypatch.setattr(
        window.activity_controller,
        "open_recycle_bin",
        lambda: bin_opened.append(True),
        raising=False,
    )
    window.navigation.setCurrentRow(Workspace.ACTIVITY)
    window.activity_controller.refresh()
    rows = {
        row.entry.operation_ids: row
        for row in window.activity_workspace.rows()
        if row.entry.kind == "duplicates"
    }
    assert set(rows) == {(newer_managed,), (older_local, older_managed)}
    for key in ((newer_managed,), (older_local, older_managed)):
        action = rows[key].action_button
        assert action is not None
        action.click()
    assert restored == [(newer_managed,), (older_managed,)]

    row = rows[(older_local, older_managed)]
    row.set_expanded(True)
    files = row.findChild(QPlainTextEdit, "activityRecycledFiles")
    assert files is not None and files.isReadOnly()
    assert paths[older_local] in files.toPlainText()
    assert older_batch in files.toPlainText()
    button = row.findChild(QPushButton, "activityOpenRecycleBin")
    if button is not None:
        button.click()
        assert bin_opened == [True]
    else:
        assert sys.platform != "win32"


# ---- the 30 s whole-queue reread in Review is a setting --------------------------------------


def test_reviews_whole_queue_reread_waits_as_the_setting_says(
    qtbot: object, tmp_path: Path
) -> None:
    from PySide6.QtWidgets import QSpinBox

    window = _window(qtbot, tmp_path, defer=False, review_queue_reread_seconds=90)
    controller = window.review_queue_controller
    assert controller.full_read_after_changes_ms() == 90_000
    # The timer a change starts takes the saved value.
    controller._full_read_timer.start(controller.full_read_after_changes_ms())
    assert controller._full_read_timer.interval() == 90_000
    controller._full_read_timer.stop()

    spin = window.findChild(QSpinBox, "reviewQueueRereadSpinBox")
    assert spin is not None
    assert (spin.minimum(), spin.maximum(), spin.value()) == (5, 600, 90)
    spin.setValue(45)
    assert window.settings_form.settings_from_controls().review_queue_reread_seconds == 45
    window._user_settings = window._user_settings.model_copy(
        update={"review_queue_reread_seconds": 45}
    )
    assert controller.full_read_after_changes_ms() == 45_000

    default = _window(qtbot, tmp_path / "default", defer=False)
    assert default.review_queue_controller.full_read_after_changes_ms() == 30_000
