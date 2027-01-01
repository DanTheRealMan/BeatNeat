"""Feedback from real window controls with a synthetic inventory and clock."""

import threading
from pathlib import Path
from typing import Any

import pytest

from beatneat.application.scan_service import ScanProgress
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.main_window import MainWindow


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> MainWindow:
    built = MainWindow(create_session_factory(create_database(tmp_path / "songs.sqlite3")))
    qtbot.addWidget(built)
    return built


def test_pool_shutdown_does_not_block_window(window: MainWindow, monkeypatch: Any) -> None:
    calls = []
    monkeypatch.setattr(
        "beatneat.ui.main_window.shutdown_worker_pool",
        lambda **kw: calls.append(threading.current_thread()),
    )
    window.close()
    assert calls and threading.current_thread() not in calls


def test_catch_up_list_read_off_window(window: MainWindow, monkeypatch: Any, qtbot: Any) -> None:
    from beatneat.application.playlist_index import playlist_index_for

    index = playlist_index_for(window._session_factory)
    reads = []

    def read(*args: Any) -> tuple[()]:
        reads.append(threading.current_thread())
        return ()

    monkeypatch.setattr(type(index), "catch_up", read)
    window.playlist_check_controller.refresh_catch_up()
    qtbot.waitUntil(lambda: bool(reads))
    assert threading.current_thread() not in reads


def test_strip_and_scan_handoff(window: MainWindow) -> None:
    scan = window.scan_controller
    bar = window.job_surface_controller.strip_controls
    scan.job.begin(7)
    scan.job.busy = lambda: True
    try:
        bar.refresh()
        assert bar.continue_button.isHidden() and not bar.pause_button.isHidden()
        scan._on_scan_progress(ScanProgress(7, None, "Scanned"))
        assert "Reading files" in window.status_label.text()
        assert "100%" not in scan.job.line()
        assert window.progress_bar.value() < window.progress_bar.maximum()
        assert window.progress_bar.text().startswith("99%")
        assert "missing files" not in window.status_label.text()
        scan._on_scan_progress(ScanProgress(7, None, "", phase="missing", step_total=2))
        assert "missing files" in scan.job.line()
        assert scan.job.progress.done == 0 and scan.job.progress.total == 2
        scan._on_scan_progress(
            ScanProgress(7, None, "", phase="playlists", step_done=5, step_total=8)
        )
        assert "playlists" in scan.job.line().lower()
        assert scan.job.progress.done == 5 and scan.job.progress.total == 8
        scan._stopped_scan_job_id = "example"
        scan.job.state = "stopped"
        bar.refresh()
        assert bar.pause_button.isHidden() and not bar.continue_button.isHidden()
    finally:
        scan.job.busy = lambda: False
        scan.job.state = "idle"


def test_filter_warns_while_old_rows_are_shown(window: MainWindow, monkeypatch: Any) -> None:
    page = window.library_page
    model = window.inventory_model
    monkeypatch.setattr(model, "rowCount", lambda *args: 8)
    monkeypatch.setattr(model, "_reload_in_flight", True)
    model.loading_changed.emit()
    assert "Reading" in page.inventory_filter_count.text()
    assert not page.inventory_table.isEnabled()
    monkeypatch.setattr(model, "_reload_in_flight", False)
    model.loading_changed.emit()
    assert page.inventory_table.isEnabled()


def test_tools_shortcut_returns_to_list(window: MainWindow) -> None:
    from beatneat.ui.navigation_map import Workspace, workspace_shortcuts

    window.navigation.setCurrentRow(Workspace.TOOLS)
    window.tools_workspace.show_checkup()
    assert window.tools_workspace.pages.currentIndex() > 0
    for (_, target), shortcut in zip(
        workspace_shortcuts(), window._workspace_shortcuts, strict=True
    ):
        if target == Workspace.TOOLS:
            shortcut.activated.emit()
    assert window.tools_workspace.pages.currentIndex() == 0


def test_large_filter_prepares_on_worker(window: MainWindow, monkeypatch: Any, qtbot: Any) -> None:
    from beatneat.ui import review_queue_controller as queues
    from beatneat.ui.navigation_map import Workspace

    window.navigation.setCurrentRow(Workspace.REVIEW)
    controller = window.review_queue_controller
    seen = []
    original = queues._prepare_review_draw

    def record(*args: Any, **kwargs: Any) -> Any:
        seen.append(threading.current_thread())
        return original(*args, **kwargs)

    monkeypatch.setattr(queues, "_prepare_review_draw", record)
    monkeypatch.setattr(queues, "_SYNC_INDEX_ROWS", -1)
    monkeypatch.setattr(window, "_defer_startup_work", True)
    controller._apply_review_filter()
    qtbot.waitUntil(lambda: bool(seen))
    assert threading.current_thread() not in seen
    qtbot.waitUntil(lambda: not controller._filter_runner.busy)


def test_unplaced_controls_cannot_cover_a_page_button(qtbot: Any) -> None:
    from PySide6.QtWidgets import QGridLayout, QPushButton, QWidget

    from beatneat.ui.job_controls import JobControlBar, tool_job
    from beatneat.ui.window_jobs import JobControls

    owner = QWidget()
    qtbot.addWidget(owner)
    grid = QGridLayout(owner)
    action = QPushButton("Check")
    grid.addWidget(action, 0, 0)
    job = tool_job(
        owner,
        "example",
        "Check",
        busy=lambda: True,
        controls=JobControls(pause=True, stop=True),
        anchor=action,
    )
    job.begin(1)
    owner.show()
    controls = owner.findChild(JobControlBar)
    if controls is not None:
        controls.refresh()
        grid.activate()
        assert controls.isHidden() or not action.geometry().intersects(controls.geometry())


def test_tools_reselected_while_leveling_opens_stays_on_the_list(
    window: MainWindow, monkeypatch: Any, qtbot: Any
) -> None:
    from beatneat.ui.navigation_map import Workspace

    window.navigation.setCurrentRow(Workspace.TOOLS)
    tools = window.tools_workspace
    monkeypatch.setattr(window, "_defer_startup_work", True)
    window.tools_wiring.open_audio_leveling()
    assert tools.pages.currentWidget() is not tools.list_page
    window.navigation_controller.activate_rail(Workspace.TOOLS)
    qtbot.waitUntil(lambda: tools.pages.currentWidget() is tools.list_page)
    qtbot.wait(10)  # let deferred layout and navigation callbacks run
    assert tools.pages.currentWidget() is tools.list_page
