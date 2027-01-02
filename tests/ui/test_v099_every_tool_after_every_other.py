"""0.9.9: a tool opens as itself, whichever tool was open before. One window opens every tool after
every other one: its title, its body and its Check are its own, and nothing on the page belongs to
a tool that has gone. The library is empty, and nothing is read from a network.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QObject
from PySide6.QtWidgets import QDialog, QLabel, QWidget

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import tool_run_labels as display
from beatneat.ui.main_window import MainWindow
from beatneat.ui.media_servers_page import TASK
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.tool_catalog import TOOL_ALIASES, TOOLS_BY_KEY
from beatneat.ui.tool_page_view import on_new_page
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tool_words import tool_name

# The tools that fill the page beside their results with something of their own.
_PANELS = ("artist_names", "folder_art", "cover_only")
# The tasks of Media servers have keys of their own.
_TASKS = tuple(key for key, alias in TOOL_ALIASES.items() if alias.key == "media_servers")
# Its refresh was a tool once. The task it is now has the key of Media servers itself.
_SHARED_KEYS = {
    "media_servers_refresh": "media_servers",
    "lossless": "sound_workshop",
    "audio_leveling": "sound_workshop",
    "audio_trim": "sound_workshop",
}
# A tool that still has the older look, which hides the redesigned page but keeps it.
_OLDER = "backup_compare"


@pytest.fixture
def window(qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[MainWindow]:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    window._user_settings = window._user_settings.model_copy(update={"plex_enabled": True})
    # A tool that opens a window instead of its page would wait here for a person.
    monkeypatch.setattr(QDialog, "exec", lambda box: pytest.fail(f"A window: {box.windowTitle()}"))
    window.navigation.setCurrentRow(int(Workspace.TOOLS))
    yield window
    window.close()


@pytest.fixture
def checks(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The tools whose check was started, by key. The check itself does not run."""

    started: list[str] = []

    def start(page: ToolRunPage, phase: str, *_args: Any, **_more: Any) -> None:
        assert page.adapter is not None and phase == "audit"
        started.append(page.adapter.key)

    monkeypatch.setattr(ToolRunPage, "_start", start)
    return started


def every_pair(count: int) -> list[int]:
    """A walk that goes from each of ``count`` places to each other one exactly once."""

    pairs = [(one, other) for one in range(count) for other in range(one + 1, count)]
    return [place for pair in pairs for place in pair] + [0]


def _gone(owner: object) -> list[str]:
    """The parts that ``owner`` still holds although Qt has deleted them."""

    return [
        name
        for name, part in vars(owner).items()
        if isinstance(part, QObject) and not shiboken6.isValid(part)
    ]


def _open(window: MainWindow, key: str) -> QWidget:
    if window.navigation.currentRow() != Workspace.TOOLS:
        window.navigation.setCurrentRow(Workspace.TOOLS)
    window.tools_workspace.open_tool(key)
    # What a tool left behind is deleted at the next turn of the event loop.
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    page = (
        window.tools_workspace.current_moved_page() or window.tools_workspace.pages.currentWidget()
    )
    assert page is not None
    return page


def _is_itself(page: QWidget, key: str, checks: list[str]) -> None:
    opened, key = key, _SHARED_KEYS.get(key, key)
    if not isinstance(page, ToolRunPage):
        titles = [label.text() for label in page.findChildren(QLabel) if label.isVisibleTo(page)]
        assert tool_name(key, TOOLS_BY_KEY[key].name) in titles
        return
    adapter: Any = page.adapter
    assert adapter is not None and adapter.key == key
    assert page.title_label.text() == display.tool_title(key, adapter.name)
    assert page.title_label.isVisibleTo(page)
    view = page._view
    assert _gone(page) == [] and (view is None or _gone(view) + _gone(view.shell) == [])
    panel = page.picture_panel
    assert (panel is not None) == (key in _PANELS)
    assert page._scoped == on_new_page(adapter)
    if on_new_page(adapter):
        assert view is not None
        shell = view.shell
        held = [shell.splitter.widget(index) for index in range(shell.splitter.count())]
        # The list of the servers has nothing beside it.
        beside = None if opened == "media_servers" else view.why if panel is None else panel
        assert shell.inspector is beside
        assert held == [shell.body] + ([] if beside is None else [beside])
        assert panel is not None or shell.body is page.table
    else:
        assert page.table.isVisibleTo(page)
    if panel is None:
        headings = [
            page.table.horizontalHeaderItem(at) for at in range(1, len(adapter.columns) + 1)
        ]
        assert [item.text() for item in headings if item is not None] == [*adapter.columns]
    tabs = {TASK} if key in {"media_servers", *_TASKS} else set()
    filters = {spec.key for spec in getattr(adapter, "filters", ())}
    assert set(page._filter_widgets) == filters | tabs
    assert set(page._option_boxes) == {spec.key for spec in getattr(adapter, "options", ())}
    page.query()  # what Check reads from the page
    checks.clear()
    page.audit_button.click()
    assert checks == ([key] if page.audit_button.isEnabled() else [])


def _walk(window: MainWindow, keys: Sequence[str], checks: list[str]) -> None:
    before = ""
    for key in keys:
        try:
            _is_itself(_open(window, key), key, checks)
        except (AssertionError, RuntimeError, AttributeError) as error:
            raise AssertionError(f"{key} after {before or 'the list'}: {error}") from error
        before = key


def test_the_walk_goes_from_every_tool_to_every_other_one() -> None:
    walk = every_pair(6)
    assert sorted(pairwise(walk)) == [
        (one, other) for one in range(6) for other in range(6) if one != other
    ]


def test_every_tool_opens_as_itself_after_every_other_one(
    window: MainWindow, checks: list[str]
) -> None:
    keys = [*TOOLS_BY_KEY, *_TASKS]
    assert {"lossless", "audio_trim", "cover_facts", "rolled_back_approvals"} <= set(keys)
    _walk(window, [keys[place] for place in every_pair(len(keys))], checks)


def test_a_tool_opens_as_itself_after_a_panel_and_a_tool_with_the_older_look(
    window: MainWindow, checks: list[str]
) -> None:
    """The older look hides the redesigned page. What a panel left there showed only when the next
    redesigned tool opened."""

    shared = [key for key in TOOLS_BY_KEY if isinstance(_open(window, key), ToolRunPage)]
    assert {*_PANELS, _OLDER, "content_mismatch"} <= {*shared}
    _walk(
        window, [key for one in _PANELS for last in shared for key in (one, _OLDER, last)], checks
    )


def test_a_tool_that_fails_while_it_opens_opens_at_the_next_click(
    window: MainWindow, checks: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Half a page is not the tool: before, it counted as open, and a click changed nothing."""

    page = _open(window, "release_ids")
    assert isinstance(page, ToolRunPage)
    built = []
    window.tools_workspace.widgets_built.connect(built.append)
    build = ToolRunPage._build_picture_panel

    def fails(*_args: Any) -> None:
        raise RuntimeError("A part is gone.")

    monkeypatch.setattr(ToolRunPage, "_build_picture_panel", fails)
    with pytest.raises(RuntimeError, match="A part is gone"):
        _open(window, "credits")
    assert page.adapter.key == "release_ids"
    failed = window.tools_workspace.moved_pages.get("credits")
    assert failed is None or failed.adapter is None
    monkeypatch.setattr(ToolRunPage, "_build_picture_panel", build)
    credits = _open(window, "credits")
    _is_itself(credits, "credits", checks)
    assert built.count(credits) == 1
