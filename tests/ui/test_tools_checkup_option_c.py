"""The approved check-up hub keeps findings primary and the catalog on demand."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QGridLayout, QLabel, QLineEdit, QPushButton, QToolButton, QWidget

from beatneat.application.library_checkup import CHECKUP_TOOLS, CheckupRunOverview
from beatneat.application.tool_states import ToolState
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.ui_state_repository import ToolAuditRecord
from beatneat.ui.design_system import StateBadge
from beatneat.ui.tool_catalog import TOOLS_BY_KEY
from beatneat.ui.tools_checkup import LibraryCheckup
from beatneat.ui.tools_workspace import ToolsCallbacks, ToolsWorkspace


@pytest.mark.parametrize(("width", "columns", "tiles"), [(1140, 5, 10), (1692, 6, 12)])
def test_checkup_grid_limits_tiles_and_moves_the_remaining_findings_to_overflow(
    qtbot: Any, width: int, columns: int, tiles: int
) -> None:
    reviewed: list[str] = []
    panel = LibraryCheckup(lambda: None, reviewed.append)
    qtbot.addWidget(panel)
    panel.resize(width, 680)
    panel.show()
    now = datetime.now(UTC)
    keys = tuple(key for key in TOOLS_BY_KEY if key in CHECKUP_TOOLS)[:13]
    states = {
        key: ToolState("ready", "To fix", audit=ToolAuditRecord(now, count, "Example finding."))
        for count, key in enumerate(keys, 1)
    }
    panel.show_results(states, plex_enabled=True)

    grid = panel.findChild(QGridLayout, "toolsFindingGrid")
    assert grid is not None
    assert grid.count() == tiles
    assert grid.itemAtPosition(0, columns - 1) is not None
    assert grid.itemAtPosition(0, columns) is None
    first = grid.itemAtPosition(0, 0).widget()
    assert first.objectName() == f"toolsFinding_{keys[-1]}"
    review = first.findChild(QPushButton)
    assert review.text() == "Review 13 \u203a"
    review.click()
    assert reviewed == [keys[-1]]
    overflow = panel.findChild(QWidget, "toolsOverflow")
    assert overflow is not None
    assert len(overflow.findChildren(QPushButton)) == len(keys) - tiles
    assert panel.findChild(QLabel, "toolsCheckupHeading").text() == "Needs attention · 13"


def test_tools_catalog_starts_collapsed_and_search_reveals_matches(
    qtbot: Any, tmp_path: Path
) -> None:
    engine = create_database(tmp_path / "catalog.sqlite3")
    workspace = ToolsWorkspace(
        create_session_factory(engine),
        lambda: object(),
        ToolsCallbacks(lambda _key: None, lambda _topic: None, lambda: None, lambda _key: None),
        plex_enabled=lambda: False,
        defer_reads=lambda: False,
    )
    qtbot.addWidget(workspace)
    workspace.resize(1140, 680)
    workspace.show()
    try:
        catalog = workspace.findChild(QToolButton, "toolsCatalogToggle")
        finder = workspace.findChild(QLineEdit, "toolsFinder")
        assert catalog is not None and catalog.text().startswith("All tools (")
        assert not workspace.list_widget.isVisibleTo(workspace)
        finder.setText("audio format")
        assert workspace.list_widget.isVisibleTo(workspace)
        assert workspace.rows["lossless"].isVisibleTo(workspace)
        assert not workspace.rows["release_ids"].isVisibleTo(workspace)
        finder.clear()
        assert not workspace.list_widget.isVisibleTo(workspace)
        catalog.click()
        assert workspace.rows["release_ids"].isVisibleTo(workspace)
        catalog.click()
        assert not workspace.list_widget.isVisibleTo(workspace)
    finally:
        workspace.shutdown()
        engine.dispose()


def test_first_tools_open_and_successful_scan_request_background_checkups(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 0.8.64: loaded first, as the desktop loads it before it builds its window (ui/app.py).
    # Otherwise the scan's duplicate comparison compiled the 56,000-line module on its worker,
    # holding the interpreter lock, and with it the GUI thread, for 1.0 to 1.7 s: past the
    # 1.5 s wait below in 2 of 10 runs.
    import beatneat.automation.service  # noqa: F401
    from beatneat.application.scan_service import ScanResult
    from beatneat.ui.checkup_job import CheckupJob
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.navigation_map import Workspace

    engine = create_database(tmp_path / "automatic.sqlite3")
    starts = []
    monkeypatch.setattr(
        CheckupJob, "start", lambda _job, *, automatic=False: starts.append(automatic)
    )
    window = MainWindow(
        create_session_factory(engine),
        cache_dir=tmp_path / "cache",
        diagnostics_log_path=tmp_path / "logs" / "synthetic.jsonl",
    )
    qtbot.addWidget(window)
    try:
        # Enable the workspace worker without starting the application's startup chores.
        window._defer_startup_work = True
        window.navigation.setCurrentRow(Workspace.TOOLS)
        qtbot.waitUntil(lambda: starts == [True], timeout=15_000)
        window.scan_controller._on_scan_finished(ScanResult(0, 0, "synthetic", cancelled=True))
        # A cancelled scan queues nothing: the single-shot request timer stays idle.
        assert not window.tools_wiring._checkup_after_change.isActive()
        qtbot.wait(70)
        assert starts == [True]
        window.scan_controller._on_scan_finished(ScanResult(0, 0, "synthetic"))
        qtbot.waitUntil(lambda: starts == [True, True], timeout=15_000)
    finally:
        window.close()
        engine.dispose()


def test_checkup_keeps_measurements_separate_even_with_saved_runs(qtbot: Any) -> None:
    panel = LibraryCheckup(lambda: None, lambda _key: None)
    qtbot.addWidget(panel)
    panel.show()
    now = datetime.now(UTC)
    states = {
        key: ToolState("ready", "To review", audit=ToolAuditRecord(now, 1, "Saved result"))
        for key in ("audio_leveling", "tempo_key", "mood", "decode_verify")
    }
    panel.show_results(states, plex_enabled=False)
    tiles = panel.findChild(QGridLayout, "toolsFindingGrid")
    assert [tiles.itemAt(index).widget().objectName() for index in range(tiles.count())] == [
        "toolsFinding_decode_verify"
    ]
    outside = panel.findChild(QWidget, "toolsOutside")
    assert "BPM and key · measures audio" in {
        badge.text() for badge in outside.findChildren(StateBadge)
    }


def test_first_checkup_shows_its_background_message_before_the_status_rows(qtbot: Any) -> None:
    panel = LibraryCheckup(lambda: None, lambda _key: None, automatic=lambda: True)
    qtbot.addWidget(panel)
    panel.show()
    panel.show_results({}, plex_enabled=False, overview=CheckupRunOverview(scope_tracks=32))
    assert not panel.findChild(QWidget, "toolsOutside").isVisibleTo(panel)
    assert "first check-up runs in the background" in panel._empty.text()

    panel.show_results(
        {
            "credits": ToolState(
                "ready", "All clear", audit=ToolAuditRecord(datetime.now(UTC), 0, "")
            )
        },
        plex_enabled=False,
    )
    outside = panel.findChild(QWidget, "toolsOutside")
    assert outside.isVisibleTo(panel)
    assert "Release IDs" in " ".join(badge.text() for badge in outside.findChildren(StateBadge))


def test_writer_desktop_offers_a_due_deep_check_as_a_manual_job(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from threading import get_ident

    from beatneat.automation import checkup_operations
    from beatneat.config import UserSettings
    from beatneat.ui.checkup_job import CheckupJob

    now = datetime(2026, 11, 29, 7, tzinfo=UTC)
    gui_thread = get_ident()
    scheduler_threads: list[int] = []

    def local_now() -> datetime:
        scheduler_threads.append(get_ident())
        return now

    monkeypatch.setattr(checkup_operations, "_local_now", local_now)
    engine = create_database(tmp_path / "desktop-deep.sqlite3")
    owner = QWidget()
    qtbot.addWidget(owner)
    job = CheckupJob(owner, lambda: None)
    starts: list[datetime | None] = []
    monkeypatch.setattr(job, "start", lambda *, deep_due=None: starts.append(deep_due))
    settings: UserSettings | None = UserSettings(library_checkup_deep_schedule="07:00")
    workspace = ToolsWorkspace(
        create_session_factory(engine),
        lambda: None,
        ToolsCallbacks(lambda _key: None, lambda _topic: None, lambda: None, lambda _key: None),
        plex_enabled=lambda: False,
        defer_reads=lambda: False,
        checkup_job=job,
        desktop_deep_settings=lambda: settings,
    )
    qtbot.addWidget(workspace)
    workspace.show()
    try:
        workspace.refresh_states()
        button = workspace.findChild(QPushButton, "toolsDeepCheckNow")
        qtbot.waitUntil(lambda: button.isVisibleTo(workspace) and button.isEnabled())
        assert scheduler_threads and gui_thread not in scheduler_threads
        assert not starts
        button.click()
        assert starts == [now]

        settings = None
        workspace.refresh_states()
        assert not button.isVisibleTo(workspace)
    finally:
        workspace.shutdown()
        job.shutdown()
        engine.dispose()
