"""0.9.9: the seams that let the tools move to the redesigned page side by side.

Each group registers its tools and openers in its own file, an old key still opens the tool it
became part of, and a tool with its own page opens in the shared frame. Synthetic fixtures only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QWidget
from tests.ui.tool_pages import open_page

from beatneat.db.engine import create_database, create_session_factory
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import (
    review_messages,
    tool_catalog,
    tools_open_audio,
    tools_open_plex,
    tools_open_tags,
)
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.tool_catalog import ADAPTERS, TOOLS_BY_KEY, ToolAlias, resolve_tool
from beatneat.ui.tool_page_view import on_new_page
from beatneat.ui.tool_run_labels import adapter_text, tool_title
from beatneat.ui.tool_shell import ToolShell
from beatneat.ui.tools_wiring import OPENERS

_GROUPS = {
    "plex": (tools_open_plex.PLEX_TOOLS, tools_open_plex.PLEX_OPENERS),
    "servers": (tools_open_plex.PLEX_TOOLS, tools_open_plex.PLEX_OPENERS),
    "tags": (tools_open_tags.TAG_TOOLS, tools_open_tags.TAG_OPENERS),
    "audio": (tools_open_audio.AUDIO_TOOLS, tools_open_audio.AUDIO_OPENERS),
}
# Opened by the workspace or the wiring itself: Genres and the tools of the Library's selection.
_ELSEWHERE = {"genres", *tools_open_audio.SCOPED_AUDIO_TOOLS}


def test_every_tool_is_registered_once_and_can_be_opened() -> None:
    from beatneat.ui.tool_places import TOOL_PLACES

    assert {k for k, p in TOOL_PLACES.items() if p.enabled} == {*TOOLS_BY_KEY, "duplicates"}
    files = [_GROUPS[key] for key in ("plex", "tags", "audio")]
    adapters = [adapter.key for tools, _openers in files for adapter in tools]
    openers = [key for _tools, mapping in files for key in mapping]
    assert len(set(adapters)) == len(adapters) and set(ADAPTERS) == set(adapters)
    assert len(set(openers)) == len(openers) and set(OPENERS) == set(openers)
    assert not set(adapters) & set(openers)
    assert set(TOOLS_BY_KEY) <= {*adapters, *openers, *_ELSEWHERE}
    # What a group's file opens is a tool of that group, or a workspace shortcut of no group.
    # Plex and the other media servers share a file.
    for family, (_tools, mapping) in _GROUPS.items():
        mine = {tool.key for tool in TOOLS_BY_KEY.values() if _GROUPS[tool.group][1] is mapping}
        others = set(TOOLS_BY_KEY) - mine
        assert not others & set(mapping), family


def test_a_text_of_each_group_file_is_one_of_the_review_messages() -> None:
    for name in ("plex", "tags", "audio", "shared"):
        module = __import__(f"beatneat.ui.messages_tools_{name}", fromlist=["*"])
        for key in vars(module):
            if key.isupper() and not key.startswith("_"):
                assert getattr(review_messages, key) is getattr(module, key)


def _texts(adapter: Any) -> list[str]:
    """Every fixed text a tool gives its page, in English."""

    found = [adapter.description, *adapter.columns]
    for name in ("subtitle", "start_text", "check_text", "apply_text", "undo_text"):
        found.append(getattr(adapter, name, "") or "")
    for spec in getattr(adapter, "filters", ()):
        found.extend((spec.label, spec.placeholder, spec.tooltip, *spec.notes))
        if not spec.choices_are_data:
            found.extend(words for words, _value in spec.choices)
    for option in getattr(adapter, "options", ()):
        found.extend((option.label, option.tooltip))
    for action in getattr(adapter, "actions", ()):
        found.extend((action.label, action.tooltip, action.progress_text))
    return [text for text in found if text]


@pytest.mark.parametrize("key", [key for key, tool in ADAPTERS.items() if on_new_page(tool)])
def test_every_text_of_a_redesigned_tool_can_be_translated(key: str, qtbot: Any) -> None:
    adapter = ADAPTERS[key]
    with using_catalog(load_catalog("pseudo")):
        plain = [text for text in _texts(adapter) if adapter_text(adapter, text) == text]
        assert not plain, "declare these in messages_tools_<group>.py"
        assert tool_title(key, TOOLS_BY_KEY[key].name) != TOOLS_BY_KEY[key].name
        # And the page shows none of them in English.
        page, _specs = open_page(qtbot, object(), adapter)
        shown = {
            text
            for widget in page.findChildren(QWidget)
            for text in (str(widget.property("text") or ""), str(widget.toolTip()))
            if text and widget.isVisibleTo(page)
        }
    assert shown and not shown & set(_texts(adapter))


def test_a_key_is_itself_until_its_tool_became_part_of_another(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert all(resolve_tool(key) == (key, {}) for key in TOOLS_BY_KEY)
    monkeypatch.setitem(
        tool_catalog.TOOL_ALIASES, "old_ids", ToolAlias("release_ids", {"folder": "C:/Music"})
    )
    assert resolve_tool("old_ids") == ("release_ids", {"folder": "C:/Music"})
    # Each caller gets its own copy: what one page changes does not reach the next.
    resolve_tool("old_ids")[1]["folder"] = "changed"
    assert resolve_tool("old_ids")[1] == {"folder": "C:/Music"}


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> MainWindow:
    database = create_database(tmp_path / "inventory.sqlite3")
    window = MainWindow(create_session_factory(database))
    qtbot.addWidget(window)
    window.show()
    return window


def test_an_old_key_opens_the_new_tool_at_its_scope(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(
        tool_catalog.TOOL_ALIASES, "old_ids", ToolAlias("release_ids", {"folder": "C:/Music"})
    )
    monkeypatch.setitem(tool_catalog.TOOL_ALIASES, "old_repair", ToolAlias("repair_files"))

    window.navigation.setCurrentRow(Workspace.TOOLS)
    # From Tools itself (a card, the check-up) and from Library > More.
    window.tools_workspace.open_tool("old_ids")
    page = window.tools_workspace.current_moved_page()  # it opens in Activity since 0.9.13
    assert page is not None
    assert page.adapter is ADAPTERS["release_ids"]
    assert page.query()["folder"] == "C:/Music"
    window.tools_wiring.open_tool("old_repair")
    page = window.tools_workspace.run_page
    assert page.adapter is not None and page.adapter.key == "repair_files"


def test_a_tool_with_its_own_page_opens_in_the_shared_frame(window: MainWindow, qtbot: Any) -> None:
    shell = ToolShell(
        "Trim silence",
        "audio-trim",
        touches=("files", "undo"),
        writing=lambda: False,
        running=lambda: False,
    )
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.tools_wiring.show_tool_form(shell)
    tools = window.tools_workspace
    # The page asks at the click with the same check as every other tool.
    assert shell.write_blocker == window.tools_wiring._tool_page_write_blocker
    assert window.navigation.currentRow() == Workspace.TOOLS
    assert shell.isVisibleTo(tools)
    # Back returns to the workspace it was opened from.
    shell.header.back_button.click()
    assert window.navigation.currentRow() == Workspace.LIBRARY

    # The page says when this window only reads, and follows a change of it.
    reason: list[str | None] = ["Another window writes to the library."]
    shell.write_blocker = lambda _action, _retry: reason[0]
    tools.refresh_write_access()
    assert shell.notice.isVisibleTo(shell)
    reason[0] = None
    tools.refresh_write_access()
    assert not shell.notice.isVisibleTo(shell)
