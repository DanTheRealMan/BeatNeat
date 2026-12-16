"""The refresh page reads receipts before it makes any request."""

from datetime import UTC, datetime
from typing import Any

from pytestqt.qtbot import QtBot

from beatneat.ui.media_servers_tool import MediaServersTool
from beatneat.ui.tool_run import STEP_APPLY, STEP_PREVIEW, STEP_REVIEW, ToolRunPage


def test_refresh_is_available_only_after_preview_and_uses_a_primary_button(qtbot: QtBot) -> None:
    receipt = "1" * 32
    calls: list[str] = []
    sent: list[list[str]] = []

    class Service:
        def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
            calls.append(operation)
            if operation == "history.activity":
                return {
                    "entries": [
                        {
                            "at": datetime.now(UTC).isoformat(),
                            "operation_ids": [receipt],
                            "title": "Edited tags",
                            "writes_files": True,
                        }
                    ]
                }
            if operation == "media_servers.refresh.preview":
                assert arguments["operation_ids"] == [receipt]
                return {
                    "operation_ids": [receipt],
                    "servers": ["Emby"],
                    "targets": {
                        "Emby": {
                            "status": "ready",
                            "mapped_change_count": 2,
                            "request_count": 1,
                            "last_reply": None,
                        }
                    },
                    "items": [
                        {
                            "operation_id": receipt,
                            "change_count": 2,
                            "folder_count": 1,
                            "mapped_change_count": 2,
                            "mapped_servers": ["Emby"],
                        }
                    ],
                    "folder_count": 1,
                    "mapped_change_count": 2,
                    "change_count": 2,
                    "left_out": 0,
                    "status": "ready",
                }
            sent.append(arguments["operation_ids"])
            return {"servers": {"emby": {"status": "accepted"}}, "receipt_count": 1}

    def unexpected_confirmation(_page: Any, _spec: Any) -> bool:
        raise AssertionError("A server refresh should not use a file-write confirmation.")

    page = ToolRunPage(Service, confirm=unexpected_confirmation)
    qtbot.addWidget(page)
    page.open_tool(MediaServersTool(), last_audit=None)
    page.apply()
    assert not sent
    page.audit()
    qtbot.waitUntil(lambda: not page.busy)
    assert page.current_step() == STEP_REVIEW
    assert calls == ["history.activity", "media_servers.refresh.preview"]
    assert not sent
    page.preview()
    qtbot.waitUntil(lambda: not page.busy)
    assert page.current_step() == STEP_PREVIEW
    assert page.apply_button.isEnabled()
    assert page.apply_button.property("kind") == "primary"
    assert "Changes files" not in page.steps.labels[STEP_APPLY].accessibleName()
    assert not sent
    page.apply()
    qtbot.waitUntil(lambda: not page.busy)
    assert sent == [[receipt]]
    assert page.current_step() == STEP_APPLY
    assert not page.undo_button.isEnabled()
    assert "Accepted the refresh request" in page.log.toPlainText()


def test_folder_scope_reports_exact_mapped_work_without_claiming_a_new_server_reply(
    qtbot: QtBot,
) -> None:
    receipt = "a" * 32
    folder = r"M:\Music\Jazz"
    calls: list[tuple[str, dict[str, Any]]] = []

    class Service:
        def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
            calls.append((operation, arguments))
            if operation == "history.activity":
                return {
                    "entries": [
                        {
                            "at": datetime.now(UTC).isoformat(),
                            "operation_ids": [receipt],
                            "title": "Edited tags",
                            "writes_files": True,
                        }
                    ]
                }
            assert arguments == {"operation_ids": [receipt], "folder": folder}
            if operation == "media_servers.refresh.preview":
                return {
                    "operation_ids": [receipt],
                    "servers": ["Emby", "Jellyfin"],
                    "targets": {
                        "Emby": {
                            "status": "ready",
                            "mapped_change_count": 3,
                            "request_count": 1,
                            "last_reply": {"status": "accepted", "at": "2026-02-01T11:00:00+00:00"},
                        },
                        "Jellyfin": {
                            "status": "unmapped",
                            "mapped_change_count": 0,
                            "request_count": 0,
                            "last_reply": None,
                        },
                    },
                    "items": [
                        {
                            "operation_id": receipt,
                            "change_count": 4,
                            "folder_count": 2,
                            "mapped_servers": ["Emby"],
                            "mapped_change_count": 3,
                        }
                    ],
                    "change_count": 4,
                    "mapped_change_count": 3,
                    "folder_count": 2,
                    "left_out": 0,
                    "status": "ready",
                }
            raise AssertionError("Audit and preview must not send a request.")

    page = ToolRunPage(Service)
    qtbot.addWidget(page)
    page.open_tool(MediaServersTool(), last_audit=None)
    page.set_filter_values({"scope": "folder", "scope_value": folder})
    page.audit()
    qtbot.waitUntil(lambda: not page.busy)
    assert page.current_step() == STEP_REVIEW
    assert page.select_key(receipt)
    assert "3 of 4" in page.details.toPlainText()
    assert "Latest saved server-wide reply" in page.details.toPlainText()
    assert "Jellyfin" not in page.details.toPlainText()
    page.preview()
    qtbot.waitUntil(lambda: not page.busy)
    assert page.current_step() == STEP_PREVIEW
    assert "1 refresh request" in page.message_label.text()
    assert "3 of 4 changes" in page.message_label.text()
    assert "1 change outside the server mappings" in page.message_label.text()
    assert [operation for operation, _ in calls] == [
        "history.activity",
        "media_servers.refresh.preview",
        "media_servers.refresh.preview",
    ]
