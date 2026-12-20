"""Tools carries a contextual request through a preceding busy step."""

from __future__ import annotations

from pathlib import Path
from threading import Event
from typing import Any

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.tool_run import AuditOutcome, ToolFilter
from beatneat.ui.tools_workspace import ToolsCallbacks, ToolsWorkspace


class _Tool:
    key = "example"
    name = "Example"
    description = "Read some albums."
    columns = ("Album",)
    why_column = "State"
    noun = "album"
    help_topic = "artwork"
    cancellable = False
    filters = (ToolFilter("folder", "Folder"),)
    takes_query = True

    def __init__(self, gate: Event | None = None) -> None:
        self.gate = gate
        self.folders: list[str] = []

    def audit(self, *_args: object, query: dict[str, Any]) -> AuditOutcome:
        self.folders.append(str(query["folder"]))
        if self.gate is not None:
            assert self.gate.wait(5)
        return AuditOutcome((), "No changes", "checked", 0)


def test_queued_tool_keeps_its_adapter_scope_and_back_link(qtbot: Any, tmp_path: Path) -> None:
    callbacks = ToolsCallbacks(
        lambda _key: None, lambda _key: None, lambda: None, lambda _key: None
    )
    session_factory = create_session_factory(create_database(tmp_path / "test.db"))
    tools = ToolsWorkspace(
        session_factory, object, callbacks, plex_enabled=lambda: False, defer_reads=lambda: False
    )
    qtbot.addWidget(tools)
    gate = Event()
    busy = _Tool(gate)
    context = _Tool()
    back = []
    tools.open_tool(busy.key, adapter=busy, audit_on_open=True)
    qtbot.waitUntil(lambda: tools.run_page.busy)
    try:
        tools.open_tool(
            context.key,
            adapter=context,
            filters={"folder": "Album 2"},
            origin=("Albums", lambda: back.append("returned")),
            audit_on_open=True,
        )
        assert tools.pending_tool == context.key
        assert tools.run_page.adapter is busy
    finally:
        gate.set()
    qtbot.waitUntil(lambda: context.folders == ["Album 2"] and not tools.run_page.busy)
    assert tools.run_page.origin == "Albums"
    tools.run_page.back_button.click()
    assert back == ["returned"]
