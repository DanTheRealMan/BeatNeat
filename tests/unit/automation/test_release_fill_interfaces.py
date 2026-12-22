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


def test_the_shared_catalog_explains_the_same_artist_lists_on_every_write_path():
    from beatneat.automation.service import _CAPABILITIES

    catalog = {item.name: item.summary for item in _CAPABILITIES}
    for operation in (
        PREVIEW,
        "review.apply.preview",
        "review.apply.bulk_preview",
        "review.album.apply.preview",
        "library.full_auto.preview",
    ):
        assert "`fill_missing_song_artists`" in catalog[operation], operation
    assert "already" in catalog[PREVIEW] and "IDs" in catalog[PREVIEW]
    assert "song_artists_note" in catalog["library.full_auto.preview"]
    for operation in (
        "library.full_auto.plan",
        "library.full_auto.execute",
        "review.apply.execute",
        "review.apply.bulk_execute",
        "review.album.apply.execute",
    ):
        assert "`song_artists`" in catalog[operation], operation


def test_the_conductor_filter_and_results_are_visible_on_the_shared_interfaces():
    from beatneat.automation.service import _CAPABILITIES

    catalog = {item.name: item.summary for item in _CAPABILITIES}
    assert "conductor_only_manual" in dispatch_arguments()[PREVIEW].all
    assert "conductor_counts" in catalog[PREVIEW]
    for operation in (
        "review.apply.preview",
        "review.apply.bulk_preview",
        "review.album.apply.preview",
        "review.apply.execute",
        "review.apply.bulk_execute",
        "review.album.apply.execute",
    ):
        assert "`conductors`" in catalog[operation], operation
