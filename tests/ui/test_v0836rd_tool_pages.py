"""0.8.36 part RD, stage 1: what the tool pages took over from the tools' own windows: the
Library's buttons open the page and fill its filters from the selection, and the results have
pages. Each tool's own tests are beside it (Artist names: test_v099i_artist_names.py, Release IDs:
test_v099a_release_ids.py, Credits: test_v099b_earlier_writes.py)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtWidgets import QPushButton
from tests.ui.test_v08x_tools_workspace import FakeTool

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.tool_page_view import on_new_page
from beatneat.ui.tool_run import AuditOutcome, ToolRow, ToolRunPage

_WAIT = 30_000


def _idle(qtbot: Any, page: ToolRunPage, check: Callable[[], bool] = lambda: True) -> None:
    qtbot.waitUntil(lambda: not page.busy and check(), timeout=_WAIT)


# -- The Library's entries ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("button", "key", "place"),
    [
        ("artistNamesButton", "artist_names", Workspace.TOOLS),
        ("releaseIdsButton", "release_ids", Workspace.ACTIVITY),
        ("creditsButton", "credits", Workspace.ACTIVITY),
    ],
)
def test_library_opens_each_tool_on_its_page_without_a_window(
    qtbot: Any, tmp_path: Path, button: str, key: str, place: Workspace
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    found = window.findChild(QPushButton, button)
    assert found is not None and found.accessibleName()
    found.click()
    assert window.navigation.currentRow() == place
    page = window.tools_workspace.current_moved_page() or window.tools_workspace.run_page
    assert page.adapter is not None and page.adapter.key == key
    assert not page.full_tool_button.isVisibleTo(page)
    filters = page._view.scope_row if on_new_page(page.adapter) else page.filters_row
    assert filters.isVisibleTo(page)
    window.close()


def test_library_selection_hints_at_artist_without_widening_file_audits(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    record = SimpleNamespace(
        album_artist="The Kingsmen; Others", artist="Kingsmen", path=Path("M:/Music/K/a.mp3")
    )
    monkeypatch.setattr(
        window.library_actions_controller, "first_selected_inventory_record", lambda: record
    )
    window.tools_wiring.open_tool("artist_names")
    page = window.tools_workspace.run_page
    assert page.filter_value("query") == "The Kingsmen"
    window.tools_wiring.open_tool("release_ids")
    page = window.tools_workspace.moved_pages["release_ids"]
    # A single selected record can hint at an artist. Only an explicit folder choice
    # may broaden the scope of a file audit, even with Library suggestions available.
    from beatneat.ui.local_lookups import Suggestions

    assert page.filter_value("folder") == ""
    assert isinstance(page._filter_widgets["folder"].completer(), Suggestions)
    window.tools_wiring.open_tool("credits")
    page = window.tools_workspace.moved_pages["credits"]
    assert page.filter_value("folder") == ""
    assert isinstance(page._filter_widgets["folder"].completer(), Suggestions)
    window.close()


def test_tool_pages_browse_loaded_results_without_extending_the_audit(
    qtbot: Any, tmp_path: Path
) -> None:
    from PySide6.QtWidgets import QComboBox, QLabel, QToolButton

    from beatneat.db.engine import create_database, create_session_factory

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    offsets: list[int] = []

    class LongTool(FakeTool):
        pages = True

        def audit(  # type: ignore[override]
            self, _service: Any, _progress: Any, _cancelled: Any, *, offset: int = 0
        ) -> AuditOutcome:
            offsets.append(offset)
            rows = tuple(
                ToolRow(f"k:{index}", (f"Act {index:03}", "", "1"), "why")
                for index in range(offset, min(offset + 26, 52))
            )
            return AuditOutcome(
                rows,
                "52 listed",
                "read",
                52,
                more_available=not offset,
                next_offset=None if offset else 26,
                total=52,
            )

    def open_page() -> ToolRunPage:
        page = ToolRunPage(object, session_factory=factory)
        qtbot.addWidget(page)
        page.show()
        page.open_tool(LongTool(), last_audit=None)
        page.audit_button.click()
        _idle(qtbot, page, lambda: len(page.rows) == 26)
        return page

    page = open_page()
    pager = page.results_pager
    last = pager.findChild(QToolButton, "pageControlsLast")
    label = pager.findChild(QLabel, "pageControlsStatus")
    picker = pager.findChild(QComboBox)
    assert not last.isEnabled() and "counted" in last.toolTip()
    picker.setCurrentIndex(picker.findData(25))
    pager.findChild(QToolButton, "pageControlsNext").click()
    assert label.text() == "Page 2"
    assert page.table.rowCount() == 1 and offsets == [0]
    assert len(page.checked_rows()) == 26

    page.load_more_button.click()
    _idle(qtbot, page, lambda: len(page.rows) == 52)
    last.click()
    assert label.text() == "Page 3 of 3"
    assert page.table.rowCount() == 2 and offsets == [0, 26]
    page.close()
    reopened = open_page()
    assert reopened.results_pager.findChild(QComboBox).currentData() == 25
