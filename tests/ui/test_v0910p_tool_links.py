"""0.9.10: the key of a retired tool opens the tool that took it in, whatever kind of tool it is.

A saved check, a Home line, a search action and Library > More can still name such a key. The
starting filters of ``TOOL_ALIASES`` reach a tool of the shared page, a tool over Library's
selection and a tool with a page of its own. Everything here is synthetic.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import tool_catalog, tools_open_audio, tools_wiring
from beatneat.ui.integrity_check_page import OUTDATED
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.repair_files_tool import FLAGGED, KINDS
from beatneat.ui.tool_catalog import ADAPTERS, ToolAlias


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> MainWindow:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    window.show()
    return window


@pytest.mark.parametrize("route", ["tools", "menu", "right_click"])
def test_write_a_cover_keeps_the_exact_library_selection(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, route: str
) -> None:
    paths = tuple(tmp_path / f"Song {i}.m4a" for i in range(4))
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    monkeypatch.setattr(
        window.library_actions_controller, "selected_inventory_paths", lambda: paths
    )
    if route == "tools":
        window.tools_wiring.open_tool_window("cover_only")
    elif route == "menu":
        window.tools_wiring.open_tool("cover_only")
    else:
        window.reviewer_decisions_controller.open_library_cover_only()
    page = window.tools_workspace.run_page
    assert page.adapter.selected_songs({}) == paths


def test_an_old_key_opens_a_tool_of_the_shared_page_with_its_filters(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(
        tool_catalog.TOOL_ALIASES, "old_ids", ToolAlias("release_ids", {"folder": "C:/Music"})
    )

    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.tools_wiring.open_tool_window("old_ids")

    page = window.tools_workspace.current_moved_page()
    assert window.navigation.currentRow() == Workspace.ACTIVITY
    assert "release_ids" not in window.tools_workspace.rows
    assert page.adapter is ADAPTERS["release_ids"]
    assert page.query()["folder"] == "C:/Music"


def test_an_old_key_opens_a_tool_with_its_own_page_with_its_filters(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[tuple[object, dict[str, Any]]] = []

    def opener(wiring: object, **start: Any) -> None:
        opened.append((wiring, start))

    monkeypatch.setitem(tools_wiring.OPENERS, "changed_files", opener)
    monkeypatch.setitem(
        tool_catalog.TOOL_ALIASES, "old_files", ToolAlias("changed_files", {"scope": "folder"})
    )
    monkeypatch.setitem(tool_catalog.TOOL_ALIASES, "older_files", ToolAlias("changed_files"))
    wiring = window.tools_wiring

    # A card, the check-up and a search action open it through Tools, too.
    window.lazy_pages.ensure(Workspace.TOOLS)
    wiring.open_tool_window("old_files")
    window.tools_workspace.open_tool("old_files")
    assert opened == [(wiring, {"filters": {"scope": "folder"}})] * 2

    # An opener without a filter is called as it always was.
    opened.clear()
    wiring.open_tool_window("older_files")
    wiring.open_tool_window("changed_files")
    assert opened == [(wiring, {})] * 2


def test_an_old_key_over_the_selection_keeps_its_filters_and_its_way_back(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    built: list[tuple[str, dict[str, Any], bool]] = []
    real = tools_open_audio.scoped_audio_tool

    def scoped(wiring: Any, key: str, *args: Any, **options: Any) -> Any:
        built.append((key, dict(options["filters"]), options["from_library"]))
        return real(wiring, key, *args, **options)

    monkeypatch.setattr(tools_open_audio, "scoped_audio_tool", scoped)
    target = sorted(tools_open_audio.SCOPED_AUDIO_TOOLS)[0]
    monkeypatch.setitem(
        tool_catalog.TOOL_ALIASES, "old_repair", ToolAlias(target, {"scope": "folder"})
    )
    window.navigation.setCurrentRow(Workspace.LIBRARY)

    window.tools_wiring.open_scoped_audio_tool_from_library("old_repair")

    assert built == [(target, {"scope": "folder"}, True)]
    page = window.tools_workspace.run_page
    assert page.adapter is not None and page.adapter.key == target
    back: Callable[[], None] = page.back_requested.emit
    back()
    assert window.navigation.currentRow() == Workspace.LIBRARY
    window.tools_wiring.open_tool_window(target)
    assert built[1:] == [(target, {}, False)]


@pytest.mark.parametrize("key", KINDS)
def test_each_old_repair_opens_repair_files_and_looks_for_that_repair_alone(
    window: MainWindow, key: str
) -> None:
    window.tools_wiring.open_tool_window(key)
    page = window.tools_workspace.run_page
    assert page.adapter is not None and page.adapter.key == "repair_files"
    query = page.query()
    assert [kind for kind in KINDS if query[kind] is True] == [key]
    # Without a selection: the files that Home and Tools counted. Opening reads nothing.
    assert query["scope"] == FLAGGED
    assert not page.busy and page.rows == ()

    window.tools_wiring.open_tool_window("repair_files")
    query = page.query()
    assert all(query[kind] is True for kind in KINDS)


def test_check_files_again_opens_the_integrity_check_at_the_older_verdicts(
    window: MainWindow,
) -> None:
    window.tools_wiring.open_tool_window("integrity_recheck")
    page = window._integrity_check_page
    assert page is not None and page.isVisibleTo(window.tools_workspace)
    assert page.cards.value() == OUTDATED and not page.running


def test_review_still_opens_lost_approvals_and_back_returns_to_review(window: MainWindow) -> None:
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_workspace.filters_rail.restore_button.click()
    assert window.navigation.currentRow() == Workspace.REVIEW
    tools = window.tools_workspace
    assert tools.place()[0] == "tool:rolled_back_approvals"
    tools.current_moved_page().back_button.click()
    assert window.review_workspace.pages.currentIndex() == 0
    assert window.navigation.currentRow() == Workspace.REVIEW


@pytest.mark.parametrize("key", ["audio_trim", "audio_leveling"])
def test_activity_reaches_the_same_workshop_part_and_back_returns(
    window: MainWindow, key: str
) -> None:
    from beatneat.ui.sound_trim import SoundTrim
    from beatneat.ui.sound_workshop import SoundLeveling

    window.navigation.setCurrentRow(Workspace.ACTIVITY)
    window.tools_wiring.open_tool(key)
    tools = window.tools_workspace
    page = tools.pages.currentWidget()
    assert isinstance(page, SoundTrim if key == "audio_trim" else SoundLeveling)
    page.header.back_button.click()
    assert window.navigation.currentRow() == Workspace.ACTIVITY


def test_an_unknown_key_opens_nothing(window: MainWindow) -> None:
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.tools_wiring.open_tool_window("never_a_tool")
    assert window.navigation.currentRow() == Workspace.LIBRARY
