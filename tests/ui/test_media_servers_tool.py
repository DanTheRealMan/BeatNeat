"""Media servers > Refresh after writes reads receipts before it makes any request."""

from datetime import UTC, datetime
from typing import Any

from pytestqt.qtbot import QtBot

from beatneat.ui.media_servers_tool import MediaServersTool
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tool_steps import PAGE_DONE, PAGE_REVIEW


def test_a_refresh_is_sent_only_after_a_check_and_asks_no_question(qtbot: QtBot) -> None:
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
    page.audit()  # and nothing is checked before a scope is chosen
    assert not sent and not calls
    page.set_filter_values({"scope": "recent"})
    page.audit()
    qtbot.waitUntil(lambda: not page.busy)
    assert page.current_step() == PAGE_REVIEW
    assert calls == ["history.activity", "media_servers.refresh.preview"]
    assert not sent
    assert not page.checked_rows() and not page.apply_button.isEnabled()
    page.set_checked([receipt])
    assert page.apply_button.isEnabled()
    # It changes other programs, so it is amber like every change.
    assert page.apply_button.property("kind") == "write"
    page.apply_button.click()
    qtbot.waitUntil(lambda: not page.busy and bool(sent))
    assert sent == [[receipt]]
    assert page.current_step() == PAGE_DONE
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
    assert page.current_step() == PAGE_REVIEW
    tool, (row,) = page.adapter, page.rows
    why = tool.why(row)
    assert "3 of the 4 changed files" in why.text
    # Its last answer is named with its age; a server without these files is not listed.
    assert [name for name, _answer in why.facts] == ["Emby"]
    assert why.facts[0][1].startswith("Accepted the refresh request")
    plan = tool.preview(page._service_factory(), [row], query=page.query())
    assert "1 refresh request" in plan.message
    assert "3 of 4 changes" in plan.message
    assert "1 change outside the server mappings" in plan.message
    assert [operation for operation, _ in calls] == [
        "history.activity",
        "media_servers.refresh.preview",
        "media_servers.refresh.preview",
    ]
