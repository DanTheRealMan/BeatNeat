"""Count the work performed when a desktop Settings category first opens."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QThread
from PySide6.QtWidgets import QApplication, QFormLayout, QWidget
from tests.ui.progress_wait import wait_for_progress

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.settings_layout import GROUP_KEYS
from beatneat.ui.settings_rehome import SourceRow
from beatneat.ui.settings_workspace import SettingsWorkspace


class _LayoutRequests(QObject):
    def __init__(self, page: QWidget) -> None:
        super().__init__()
        self.page = page
        self.count = 0

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            event.type() == QEvent.Type.LayoutRequest
            and isinstance(watched, QWidget)
            and (watched is self.page or self.page.isAncestorOf(watched))
        ):
            self.count += 1
        return False


@pytest.fixture
def workspace(qtbot: Any, tmp_path: Path) -> Iterator[SettingsWorkspace]:
    engine = create_database(tmp_path / "inventory.sqlite3")
    window = MainWindow(
        create_session_factory(engine), user_settings=UserSettings(), defer_startup_work=True
    )
    qtbot.addWidget(window)
    window.resize(1500, 880)
    window.show()
    window.navigation_controller.go_to_workspace(Workspace.SETTINGS)
    workspace = window.settings_workspace
    current = workspace.group_stack.currentIndex()
    try:
        wait_for_progress(
            qtbot, lambda: workspace._groups[current].attached, lambda: len(workspace._form_editors)
        )
        yield workspace
    finally:
        window.close()
        engine.dispose()


def test_first_category_open_shows_its_heading_before_building_rows(
    qtbot: Any, workspace: SettingsWorkspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    current = workspace.group_stack.currentIndex()
    index = GROUP_KEYS.index("albums")
    group = workspace._groups[index]
    assert not group.attached
    app = QApplication.instance()
    assert app is not None

    requests = _LayoutRequests(group.page)
    app.installEventFilter(requests)
    add_row = SettingsWorkspace._add_row
    rows: list[str] = []

    def count(
        self: SettingsWorkspace, form: QFormLayout, row: SourceRow, depth: int = 0
    ) -> QWidget:
        assert QThread.currentThread() is app.thread()
        rows.append(row.key)
        return add_row(self, form, row, depth)

    monkeypatch.setattr(SettingsWorkspace, "_add_row", count)
    try:
        workspace.group_index.setCurrentRow(index)
        assert group.page.isVisible()
        assert group.header is not None
        assert len(rows) == 0
        assert not group.attached
        assert len(group.page.findChildren(QWidget)) < 20

        turns: list[int] = []
        finished = 0

        def count_turn() -> None:
            nonlocal finished
            turns.append(len(rows) - finished)
            finished = len(rows)

        workspace._group_build_timer.timeout.connect(count_turn)
        wait_for_progress(qtbot, lambda: group.attached, lambda: len(rows))
        assert len(rows) > 30 and sum(turns) == len(rows)
        assert 0 < max(turns) <= 20
        assert sum(count > 0 for count in turns) >= 3

        # Settle each bounded turn, then prove the group's layout stops requesting work.
        for _ in range(20):
            QApplication.processEvents()
        assert requests.count > 0
        requests.count = 0
        built = len(rows)
        for _ in range(10):
            QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
            QApplication.processEvents()
        assert requests.count == 0 and len(rows) == built

        workspace.group_index.setCurrentRow(current)
        workspace.group_index.setCurrentRow(index)
        assert len(rows) == built
    finally:
        app.removeEventFilter(requests)


def test_switch_suspends_the_build_and_open_setting_finishes_the_target(
    qtbot: Any, workspace: SettingsWorkspace
) -> None:
    albums = GROUP_KEYS.index("albums")
    covers = GROUP_KEYS.index("covers")
    group = workspace._groups[albums]
    workspace.group_index.setCurrentRow(albums)
    assert group.page.isVisible() and not group.attached
    # Turning the rail into a narrow selector must not force all the pending rows.
    workspace._set_narrow(not workspace.narrow)
    assert not group.attached

    workspace.group_index.setCurrentRow(covers)
    wait_for_progress(
        qtbot, lambda: workspace._groups[covers].attached, lambda: len(workspace._form_editors)
    )
    assert not group.attached and not group.page.isVisible()

    name = SETTINGS_BY_FIELD["album_choice_same_day_duet_albums"].control
    target = workspace.open_setting("albums", name)
    assert group.attached and workspace.current_group() == "albums"
    assert target is not None and target.isVisible()
    assert workspace.advanced_toggle("albums", "album_choice").isChecked()
    assert len(group.page.findChildren(QWidget, name)) == 1
