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
        built = len(rows)
        # A busy computer needs more turns to come to rest. A layout that keeps asking for work
        # never gets through ten turns without a request, however often it is asked.
        for _ in range(40):
            requests.count = 0
            for _ in range(10):
                QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
                QApplication.processEvents()
            if requests.count == 0:
                break
            qtbot.wait(25)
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


def test_recovery_folder_cannot_move_under_a_click_while_settings_load(
    qtbot: Any,
    qtlog: Any,
    workspace: SettingsWorkspace,
) -> None:
    group = workspace._groups[GROUP_KEYS.index("safety")]
    workspace.group_index.setCurrentRow(GROUP_KEYS.index("safety"))
    positions = []

    def read_position() -> None:
        control = workspace.find_control(SETTINGS_BY_FIELD["backup_directory"].control, build=False)
        if control is not None and control.isVisible():
            positions.append(control.mapToGlobal(control.rect().center()).y())

    # Sample what the person sees. Inside a timer callback a newly inserted widget
    # still has its default geometry until Qt delivers the layout request.
    class Paints(QObject):
        def eventFilter(self, watched: QObject, event: QEvent) -> bool:
            if event.type() == QEvent.Type.Paint:
                read_position()
            return False

    paints = Paints(group.page)

    def paint_first_frame() -> None:
        if group.attached:
            # A queued paint can arrive before Qt's deferred show of a new layout child.
            group.page.update()
            QCoreApplication.sendPostedEvents(workspace.window(), QEvent.Type.UpdateRequest)

    group.page.installEventFilter(paints)
    workspace._group_build_timer.timeout.connect(paint_first_frame)
    try:
        wait_for_progress(qtbot, lambda: group.attached, lambda: len(workspace._form_editors))
        qtbot.waitUntil(lambda: bool(positions))
        qtbot.wait(100)
        read_position()
    finally:
        workspace._group_build_timer.timeout.disconnect(paint_first_frame)
        group.page.removeEventFilter(paints)
    assert max(positions) - min(positions) < 10
    assert not any("QWidget::setTabOrder" in record.message for record in qtlog.records)


def test_search_builds_in_turns_and_does_not_steal_focus_after_leaving(
    qtbot: Any, workspace: SettingsWorkspace
) -> None:
    workspace.search_box.setText("FFmpeg")
    workspace.search_box.returnPressed.emit()
    index = workspace.group_stack.currentIndex()
    group = workspace._groups[index]
    assert group.page.isVisible() and not group.attached
    workspace.search_box.setText("Recovery folder")
    workspace.search_box.returnPressed.emit()
    recovery = workspace._groups[workspace.group_stack.currentIndex()]
    wait_for_progress(qtbot, lambda: recovery.attached, lambda: len(workspace._form_editors))
    assert not group.attached
    name = SETTINGS_BY_FIELD["backup_directory"].control
    assert workspace.window().focusWidget() is workspace.find_control(name)
    workspace.group_index.setCurrentRow(index)
    wait_for_progress(qtbot, lambda: group.attached, lambda: len(workspace._form_editors))
    assert "FFmpeg" not in workspace.search_status.text()


def test_fast_typing_builds_only_the_final_matches_and_enter_uses_them(
    qtbot: Any, workspace: SettingsWorkspace
) -> None:
    inserted: list[int] = []
    workspace.search_box.setText("FFmpeg")
    workspace.search_box.selectAll()
    workspace.search_results.model().rowsInserted.connect(
        lambda _parent, first, last: inserted.append(last - first + 1)
    )
    qtbot.keyClicks(workspace.search_box, "Recovery folder")
    assert not inserted
    assert not workspace.search_results.isVisible()
    workspace.search_box.returnPressed.emit()
    qtbot.waitUntil(lambda: workspace._pending_search is None, timeout=15000)
    assert "Recovery folder" in workspace.search_status.text()
    assert workspace.window().focusWidget() is workspace.find_control(
        SETTINGS_BY_FIELD["backup_directory"].control
    )
    workspace.search_box.selectAll()
    qtbot.keyClicks(workspace.search_box, "FFmpeg")
    qtbot.waitUntil(workspace.search_results.isVisible)
    assert "ffmpeg" in workspace.search_results.item(0).text().casefold()


def test_help_does_not_promise_the_old_number_of_sections() -> None:
    from beatneat.ui.help_cards import topic_card

    card = topic_card("settings", "", display=True)
    assert "eight groups" not in (card.answer + card.blurb).lower()
    assert "search" in card.answer.lower()
