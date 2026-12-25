"""The Kodi file tool confirms exactly the lines the saved-device check returned."""

from __future__ import annotations

from typing import Any
from unittest.mock import Mock

import pytest

from beatneat.application.playlist_catch_up import undo_id
from beatneat.ui.kodi_playlist_tool import EXECUTE, PREVIEW, UNDO, KodiPlaylistTool
from beatneat.ui.tool_catalog import TOOL_ALIASES
from beatneat.ui.tool_run import ToolRow


def test_kodi_playlist_tool_checks_and_confirms_the_whole_plan() -> None:
    class Service:
        def __init__(self) -> None:
            self.calls: list[tuple[str, dict[str, Any]]] = []

        def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
            self.calls.append((operation, arguments))
            if operation == PREVIEW:
                entry = {
                    "before": "smb://kodi.invalid/Music/Old.mp3",
                    "after": "smb://kodi.invalid/Music/New.mp3",
                }
                return {
                    "device": "Living room",
                    "folder": "Kodi playlists",
                    "confirmation_id": "a" * 64,
                    "playlists": [
                        {
                            "path": "Evening.m3u8",
                            "entries": [
                                {"line": 2, **entry},
                                {"line": 5, **entry},
                            ],
                        },
                    ],
                    "playlist_problems": [{"path": "Rules.xsp", "reason": "Unsupported"}],
                }
            if operation == EXECUTE:
                return {
                    "operation_id": "b" * 32,
                    "changed": ["Evening.m3u8"],
                    "undo_operation_id": "b" * 32,
                    "stopped": False,
                    "message": "The playlist was repaired.",
                }
            return {
                "operation_id": undo_id("b" * 32),
                "restored": ["Evening.m3u8"],
                "message": "The playlist is back.",
            }

    assert TOOL_ALIASES["kodi_playlists"].key == "media_servers"
    service = Service()
    tool = KodiPlaylistTool()

    def progress(*_args: object) -> None:
        pass

    audit = tool.audit(service, progress, lambda: False, query={"device": "Living room"})
    selected = tuple(row for row in audit.rows if row.selectable)
    assert len(selected) == 2
    assert [tool.why(row).text for row in audit.rows if not row.selectable] == ["Unsupported"]
    assert tool.preview(service, selected[:1]).spec is None
    preview = tool.preview(service, selected)
    assert preview.spec is not None and preview.spec.kind == "write"
    assert "2 confirmed playlist entries" in preview.spec.summary
    assert len(preview.spec.rows) == 2
    applied = tool.apply(service, preview, progress)
    # One playlist changed. The page counts what it lists: its two entries.
    assert (applied.count, applied.undo_operation_id) == (2, "b" * 32)
    assert applied.written == tuple(row.key for row in selected)
    assert tool.undo_spec(applied).kind == "write"
    assert tool.undo(service, "b" * 32) == "The playlist is back."
    assert service.calls == [
        (PREVIEW, {"device": "Living room"}),
        (EXECUTE, {"device": "Living room", "confirmation_id": "a" * 64}),
        (UNDO, {"operation_id": "b" * 32}),
    ]


def _check(tool: KodiPlaylistTool, service: Mock) -> tuple[ToolRow, ...]:
    service.invoke.return_value = {
        "device": "Den",
        "confirmation_id": "a" * 64,
        "playlists": [
            {
                "path": "Mix.m3u8",
                "entries": [
                    {"line": line, "before": "Old.mp3", "after": "New.mp3"} for line in (2, 4)
                ],
            }
        ],
    }
    return tool.audit(service, Mock(), lambda: False, query={"device": "Den"}).rows


def test_the_same_line_twice_or_a_different_device_cannot_stand_for_the_checked_plan() -> None:
    tool, service = KodiPlaylistTool(), Mock()
    rows = _check(tool, service)
    assert tool.preview(service, rows[:1] * 2).spec is None
    assert tool.preview(service, rows, query={"device": "Elsewhere"}).spec is None
    service.invoke.assert_called_once_with(PREVIEW, {"device": "Den"})


@pytest.mark.parametrize("change", [{"device": "Elsewhere"}, {"confirmation_id": ""}])
def test_a_check_for_another_device_or_without_an_id_cannot_offer_repairs(
    change: dict[str, str],
) -> None:
    tool, service = KodiPlaylistTool(), Mock()
    _check(tool, service)
    service.invoke.return_value.update(change)
    with pytest.raises(ValueError, match="check"):
        tool.audit(service, Mock(), lambda: False, query={"device": "Den"})


@pytest.mark.parametrize("fault", ["missing", "wrong_receipt", "no_files", "lost"])
@pytest.mark.parametrize("phase", [EXECUTE, UNDO])
def test_an_incomplete_or_unrelated_reply_cannot_claim_a_kodi_playlist_change(
    phase: str, fault: str
) -> None:
    tool, service = KodiPlaylistTool(), Mock()
    rows = _check(tool, service)
    preview = tool.preview(service, rows)
    receipt = "b" * 32
    reply = {
        "operation_id": receipt if phase == EXECUTE else undo_id(receipt),
        "message": "Success.",
        "stopped": False,
        "undo_operation_id": receipt,
        "changed" if phase == EXECUTE else "restored": [] if fault == "no_files" else ["Mix.m3u8"],
    }
    if fault == "wrong_receipt":
        reply["operation_id"] = "c" * 32
    if fault == "lost":
        service.invoke.side_effect = OSError("Disconnected")
    service.invoke.return_value = {} if fault == "missing" else reply
    with pytest.raises(ValueError, match="Activity"):
        if phase == EXECUTE:
            tool.apply(service, preview, Mock())
        else:
            tool.undo(service, receipt)
    assert service.invoke.call_count == 2


def test_only_checked_playlists_count_and_a_stopped_repair_can_report_no_changes() -> None:
    tool, service = KodiPlaylistTool(), Mock()
    preview = tool.preview(service, _check(tool, service))
    service.invoke.return_value = {
        "operation_id": "b" * 32,
        "message": "Stopped before the first change.",
        "stopped": True,
        "undo_operation_id": None,
        "changed": [],
    }
    stopped = tool.apply(service, preview, Mock())
    assert stopped.message == "Stopped before the first change."
    assert stopped.count == 0 and stopped.undo_operation_id is None
    service.invoke.return_value["changed"] = ["Elsewhere.m3u8"]
    with pytest.raises(ValueError, match="Activity"):
        tool.apply(service, preview, Mock())


def test_the_playlist_check_offers_the_devices_of_settings() -> None:
    tool = KodiPlaylistTool(("Den", "Upstairs"))
    device = tool.filters[0]
    assert device.key == "device" and device.kind == "choice"
    assert device.choices == (("Den", "Den"), ("Upstairs", "Upstairs"))
    # A window that knows no device lets the person type its name.
    assert KodiPlaylistTool().filters[0].kind == "text"
