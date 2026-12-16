"""The Tools hub uses recorded findings and keeps every audit opt-in."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from threading import get_ident
from typing import Any

import pytest
from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import QGridLayout, QLineEdit, QPushButton, QWidget

from beatneat.application.library_checkup import CHECKUP_TOOLS
from beatneat.application.tool_states import read_tool_states
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.ui_state_repository import ToolAuditRecord, ToolAuditRepository
from beatneat.ui import tools_workspace
from beatneat.ui.checkup_job import CheckupJob
from beatneat.ui.design_system import StateBadge
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.tools_workspace import ToolsCallbacks, ToolsWorkspace


def test_the_checkup_ranks_completed_audits_and_finds_tools(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "synthetic.sqlite3"))
    checked = datetime.now(UTC)
    with factory.begin() as session:
        path = tmp_path / "Synthetic.mp3"
        session.add(
            InventoryRecordModel(
                path=str(path),
                normalized_path=str(path).casefold(),
                filename=path.name,
                size_bytes=100,
                modified_time_ns=100,
                status="ok",
                discovered_at=checked,
            )
        )
        session.flush()
        checked = datetime.now(UTC)
        audits = ToolAuditRepository(session)
        for key, found, summary in (
            ("artist_names", 2, "Two artists use several spellings."),
            ("release_ids", 11, "Eleven files have older release IDs."),
            ("credits", 0, "No missing credits."),
        ):
            audits.save(key, ToolAuditRecord(checked, found, summary))

    reads: list[int] = []
    started: list[str] = []

    def read(factory_arg: Any) -> Any:
        reads.append(get_ident())
        return read_tool_states(factory_arg)

    monkeypatch.setattr(tools_workspace, "read_tool_states", read)
    workspace = ToolsWorkspace(
        factory,
        lambda: object(),
        ToolsCallbacks(started.append, lambda _topic: None, lambda: None, lambda _key: None),
        plex_enabled=lambda: False,
        defer_reads=lambda: True,
    )
    qtbot.addWidget(workspace)
    workspace.resize(1040, 690)
    workspace.show()
    try:
        refresh = workspace.findChild(QPushButton, "toolsRefreshResults")
        assert refresh is not None
        assert refresh.text() == "Refresh results"
        assert workspace.findChild(QGridLayout, "toolsFindingGrid").count() == 0
        refresh.click()
        qtbot.waitUntil(lambda: workspace.state("release_ids") is not None)
        assert reads and all(thread != get_ident() for thread in reads)
        assert not workspace.run_page_built and not started

        grid = workspace.findChild(QGridLayout, "toolsFindingGrid")
        assert grid is not None
        first = grid.itemAtPosition(0, 0).widget()
        second = grid.itemAtPosition(0, 1).widget()
        assert first.objectName() == "toolsFinding_release_ids"
        assert second.objectName() == "toolsFinding_artist_names"
        assert "11" in first.accessibleName() and "Checked" in first.toolTip()

        outside = workspace.findChild(QWidget, "toolsOutside")
        assert outside is not None and outside.isVisibleTo(workspace)
        assert "Audio leveling · measures audio" in {
            badge.text() for badge in outside.findChildren(StateBadge)
        }
        clear = workspace.findChild(QWidget, "toolsClear")
        assert clear is not None and clear.isVisibleTo(workspace)
        assert [badge.text() for badge in clear.findChildren(StateBadge)] == ["Credits"]
        assert not started and not workspace.run_page_built

        opened: list[tuple[str, bool]] = []
        monkeypatch.setattr(
            workspace,
            "open_tool",
            lambda key, *, audit_on_open=False: opened.append((key, audit_on_open)),
        )
        button = first.findChild(QPushButton)
        assert button is not None and button.text() == "Review 11 \u203a"
        button.click()
        assert opened == [("release_ids", True)]

        finder = workspace.findChild(QLineEdit, "toolsFinder")
        assert finder is not None
        workspace.activateWindow()
        workspace.setFocus()
        qtbot.keyClick(workspace, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
        qtbot.waitUntil(finder.hasFocus)
        finder.setText("audio format")
        assert workspace.rows["lossless"].isVisibleTo(workspace)
        assert not workspace.rows["release_ids"].isVisibleTo(workspace)
        finder.clear()
        assert not workspace.rows["release_ids"].isVisibleTo(workspace)
        assert not workspace.rows["plex_artists"].isVisibleTo(workspace)
    finally:
        workspace.shutdown()


def test_check_again_updates_cards_and_counts_in_activity(qtbot: Any, tmp_path: Path) -> None:
    from beatneat.automation.service import AutomationService
    from beatneat.config import AppPaths

    engine = create_database(tmp_path / "checkup.sqlite3")
    factory = create_session_factory(engine)
    paths = AppPaths(
        data_dir=tmp_path,
        cache_dir=tmp_path / "cache",
        log_dir=tmp_path / "logs",
        database_path=tmp_path / "checkup.sqlite3",
    )
    service = AutomationService(paths=paths, engine=engine, session_factory=factory)
    owner = QObject()
    job = CheckupJob(owner, lambda: service)
    workspace = ToolsWorkspace(
        factory,
        lambda: service,
        ToolsCallbacks(lambda _key: None, lambda _topic: None, lambda: None, lambda _key: None),
        plex_enabled=lambda: False,
        defer_reads=lambda: True,
        checkup_job=job,
    )
    qtbot.addWidget(workspace)
    try:
        start = workspace.findChild(QPushButton, "toolsRefreshResults")
        assert start is not None and start.text() == "Check again"
        start.click()
        qtbot.waitUntil(lambda: job.run.get("status") == "completed", timeout=10_000)
        qtbot.waitUntil(lambda: service.library_checkup_summary()["checks"] == 4)
        assert job.job.progress.total == len(CHECKUP_TOOLS)
        assert job.job.progress.done == len(CHECKUP_TOOLS)
    finally:
        workspace.shutdown()
        job.shutdown()
        service.close()


def test_empty_duplicates_rail_waits_until_you_leave(qtbot: Any, tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "duplicates.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    try:
        item = window.navigation.item(Workspace.DUPLICATES)
        window.navigation.setCurrentRow(Workspace.DUPLICATES)
        window.tools_wiring._on_duplicate_menu_read("", (0, 0))
        assert not item.isHidden()
        assert window.current_workspace() == Workspace.DUPLICATES
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        assert item.isHidden()
        window.navigation.setCurrentRow(Workspace.TOOLS)
        window.tools_workspace.duplicates_button.click()
        assert window.current_workspace() == Workspace.DUPLICATES
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        window.tools_wiring._on_duplicate_menu_read("", (0, 3))
        assert not item.isHidden()
        assert window.tools_workspace.duplicates_button.text() == "Review 3 past removals"
    finally:
        window.close()
