"""The Tools hub uses recorded findings and keeps every audit opt-in."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from threading import get_ident
from typing import Any

import pytest
from PySide6.QtCore import QObject
from PySide6.QtWidgets import QLineEdit, QPushButton, QWidget

from beatneat.application.library_checkup import CHECKUP_TOOLS
from beatneat.application.tool_states import read_tool_states
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.ui_state_repository import ToolAuditRecord, ToolAuditRepository
from beatneat.ui import tools_workspace
from beatneat.ui.checkup_job import CheckupJob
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
        # The check-up's page is made when it opens.
        assert workspace.findChild(QPushButton, "toolsRefreshResults") is None
        workspace.show_checkup()
        refresh = workspace.findChild(QPushButton, "toolsRefreshResults")
        assert refresh is not None
        assert refresh.text() == "Refresh results"
        checkup = workspace._checkup
        assert checkup.needs == 0 and not checkup._list.isVisibleTo(checkup)
        refresh.click()
        qtbot.waitUntil(lambda: workspace.state("release_ids") is not None)
        workspace.show_list()
        assert reads and all(thread != get_ident() for thread in reads)
        assert not workspace.run_page_built and not started

        card = workspace.list_page.checkup_panel
        assert card.toggle.text() == "Show findings 2"
        card.toggle.click()
        assert workspace.pages.currentWidget() is workspace.list_page
        assert {"release_ids", "artist_names"} == set(card.rows)
        card.menu.actions()[-1].trigger()
        assert workspace.pages.currentWidget() is checkup
        first, second = checkup._visible_rows()
        assert "release_ids" not in workspace.rows
        assert first.objectName() == "toolsFinding_release_ids"
        assert second.objectName() == "toolsFinding_artist_names"
        assert "11" in first.accessibleName() and first.toolTip() == (
            "Eleven files have older release IDs."
        )

        outside = workspace.findChild(QWidget, "toolsOutside")
        assert outside is not None and outside.isVisibleTo(workspace)
        assert "Audio leveling, BPM and key" in checkup._outside_row.words.text()
        assert "they measure audio" in checkup._outside_row.words.text()
        clear = workspace.findChild(QWidget, "toolsClear")
        assert clear is not None and clear.isVisibleTo(workspace)
        assert checkup._clear_row.words.text() == "Credits"
        assert not started and not workspace.run_page_built

        opened: list[tuple[str, bool]] = []
        monkeypatch.setattr(
            workspace,
            "open_tool",
            lambda key, *, audit_on_open=False, origin=None: opened.append((key, audit_on_open)),
        )
        button = first.findChild(QPushButton)
        assert button is not None and button.text() == "Review 11"
        button.click()
        assert opened == [("release_ids", True)]

        workspace.show_list()
        finder = workspace.findChild(QLineEdit, "toolsFinder")
        assert finder is not None
        workspace.activateWindow()
        workspace.setFocus()
        workspace.find_tool()  # Ctrl+K is the window's: test_v0910_find_tool_anywhere
        qtbot.waitUntil(finder.hasFocus)
        finder.setText("audio format")
        found = workspace.list_page.results.matches[0]
        assert (found.key, found.opens) == ("sound_workshop", "lossless")
        assert not workspace.rows["artist_names"].isVisibleTo(workspace)
        finder.clear()
        # Covers, names and genres has something to do, so it is the open group.
        assert workspace.rows["artist_names"].isVisibleTo(workspace)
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
        workspace.show_checkup()
        start = workspace.findChild(QPushButton, "toolsRefreshResults")
        assert start is not None and start.text() == "Check again"
        start.click()
        qtbot.waitUntil(lambda: job.run.get("status") == "completed", timeout=10_000)
        # The library is empty: the check-up ran, and nothing says that all is well.
        ended = service.library_checkup_summary()
        assert ended["checks"] == 0 and not ended["clear"]
        assert ended["last_run"]["finished_at"] is not None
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
        duplicates = window.tools_workspace.list_page.duplicates_row
        assert duplicates is not None and duplicates.badge is None
        duplicates.click()
        assert window.current_workspace() == Workspace.DUPLICATES
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        window.tools_wiring._on_duplicate_menu_read("", (0, 3))
        assert not item.isHidden()
        assert duplicates.badge is not None
        assert duplicates.badge.text().endswith("3 past removals to review")
    finally:
        window.close()
