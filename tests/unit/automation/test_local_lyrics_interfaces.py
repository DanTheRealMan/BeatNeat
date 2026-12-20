"""The local lyrics operations have one contract for all clients."""

from __future__ import annotations

import pytest
from scripts.operation_reference import dispatch_arguments

from beatneat.automation import interface_map
from beatneat.automation.ai_app_limits import allowed_while_off
from beatneat.ui import tool_server_service


@pytest.mark.parametrize(
    ("action", "fields"),
    [
        ("preview", {"inventory_id", "path", "direction", "number", "lyric_file"}),
        ("exports", {"inventory_id", "path"}),
        ("execute", {"direction", "confirmation_id"}),
        ("undo", {"operation_id"}),
        ("interrupted", set()),
        ("keep", {"operation_id", "event_index", "confirm"}),
    ],
)
def test_lyrics_commands_delegate_through_every_interface(action, fields):
    name = "library.lyrics.local." + action
    assert interface_map.http_routes_by_operation()[name] == [
        "POST /v1/library/lyrics/local/" + action
    ]
    assert interface_map.mcp_tools_by_operation()[name] == ["library_lyrics_local_" + action]
    assert set(dispatch_arguments()[name].all) == fields
    assert name in tool_server_service._INVOKE
    assert (name in allowed_while_off()) == (action in {"exports", "preview", "interrupted"})


def test_rename_undo_preview_exposes_lyrics_that_cannot_follow():
    name = "library.rename.undo.preview"
    assert interface_map.http_routes_by_operation()[name] == [
        "POST /v1/library/rename/undo/{operation_id}/preview"
    ]
    assert interface_map.mcp_tools_by_operation()[name] == ["library_rename_undo_preview"]
    assert set(dispatch_arguments()[name].all) == {"operation_id"}
    assert name in allowed_while_off()
