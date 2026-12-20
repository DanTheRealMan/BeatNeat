"""Every caller submits the same bounded finished-song operation."""

from scripts.operation_reference import dispatch_arguments

from beatneat.automation import interface_map
from beatneat.automation.release_fill import PREVIEW, ReleasePreviewRequest
from beatneat.ui import tool_server_service


def test_release_preview_is_typed_for_http_mcp_cli_and_the_remote_desktop():
    assert interface_map.http_routes_by_operation()[PREVIEW] == [
        "POST /v1/library/tags/release/preview"
    ]
    assert interface_map.mcp_tools_by_operation()[PREVIEW] == ["library_tags_release_preview"]
    assert set(dispatch_arguments()[PREVIEW].all) == set(ReleasePreviewRequest.model_fields)
    assert PREVIEW in tool_server_service._INVOKE and PREVIEW in tool_server_service._SUBMIT_RUNS
