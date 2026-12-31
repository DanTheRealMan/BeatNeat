"""What the person can do from the rail and the shared tools table."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton, QTableWidget
from pytestqt.qtbot import QtBot
from tests.ui.test_v08x_tools_workspace import FakeTool, _page, _wait_idle

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


def test_tools_again_returns_to_list_and_keeps_spoken_names(qtbot: QtBot, tmp_path: Path):
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    window.show()
    rail = window.navigation

    def tools():
        rect = rail.visualItemRect(rail.item(Workspace.TOOLS))
        qtbot.mouseClick(rail.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())

    tools()
    workspace = window.tools_workspace
    workspace.open_tool("artist_names")
    assert workspace.pages.currentIndex() != 0
    tools()
    assert workspace.pages.currentIndex() == 0
    table = QTableWidget(workspace)
    table.setAccessibleName("Results")
    button = QPushButton("Check", workspace)
    button.setToolTip("Read every song in this folder.")
    window.navigation_controller.install_control_help(workspace)
    assert table.accessibleName() == "Results"
    assert not table.toolTip()
    assert button.toolTip() == "Read every song in this folder."


def test_whole_operation_has_one_choice_and_unavailable_rows_have_no_boxes(qtbot: QtBot):
    class Whole(FakeTool):
        page_style = "scope"
        takes_all = True
        tick_all_takes_choices = True

    page = _page(qtbot, lambda *_: False)
    page.open_tool(Whole(), last_audit=None)
    page.audit()
    _wait_idle(qtbot, page)
    assert page.table.isColumnHidden(0)
    assert page._view.shell.bar.all_button.isVisibleTo(page)
    page.set_checked([])
    page._view.shell.bar.all_button.click()
    assert {r.key for r in page.checked_rows()} == {"a", "b"}
    page.open_tool(FakeTool(), last_audit=None)
    page.audit()
    _wait_idle(qtbot, page)
    assert not page.table.isColumnHidden(0)
    assert page.table.item(2, 0).data(Qt.ItemDataRole.CheckStateRole) is None
    assert page.table.item(0, 0).data(Qt.ItemDataRole.CheckStateRole) is not None
