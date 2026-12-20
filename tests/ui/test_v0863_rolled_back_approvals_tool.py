"""0.8.63: Tools > Approvals put back by a failed Apply, and the one-line notice.

The page lists the files whose approvals a failed Apply marked as used although it put the files
back (``review.rolled_back_approvals.preview``), gives the ticked ones back after one
confirmation and undoes it; a file in doubt is shown with its reason and cannot be ticked, and
a file no longer in the library is listed apart with no action. The notice is information, not a
failure: Home's Configuration and health carries it, and Show the files… opens the tool.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QPushButton

from beatneat.automation.rolled_back_approval_operations import NOT_IN_LIBRARY, TOOL_NAME
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.help_cards import TOPIC_CARDS
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.rolled_back_approvals_tool import RolledBackApprovalsTool
from beatneat.ui.tool_catalog import ADAPTERS, TOOLS_BY_KEY
from beatneat.ui.tool_server_service import _OPERATIONS
from beatneat.ui.window_banners import ROLLED_BACK_APPROVALS_KEY

_APPROVED = {
    "title": "Hold Your Head Up",
    "artist": "Argent",
    "album": "All Together Now",
    "date": "1972",
    "genre": None,
}


def _item(record_id: int, path: str, reason: str, text: str) -> dict[str, Any]:
    return {
        "record_id": record_id,
        "path": path,
        "title": "Hold Your Head Up",
        "artist": "Argent",
        "approved": _APPROVED,
        "reason": reason,
        "reason_text": text,
    }


class _Service:
    """The operations' answers, recorded."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def preview_rolled_back_approvals(self, **arguments: Any) -> dict[str, Any]:
        self.calls.append(("preview", arguments))
        return {
            "items": [
                _item(
                    1978,
                    r"X:\Music\Argent - Hold Your Head Up.mp3",
                    "failed_batch",
                    "A Bulk Apply wrote it and put it back.",
                )
            ],
            "left_out": [_item(7, r"X:\Music\b.mp3", "newer_decision", "A newer decision.")],
            "not_in_library": [
                _item(1601, r"X:\Music\c.mp3", "unavailable", f"{NOT_IN_LIBRARY}: removed.")
            ],
            "confirmation_id": "c" * 64,
        }

    def execute_rolled_back_approvals(self, **arguments: Any) -> dict[str, Any]:
        self.calls.append(("execute", arguments))
        return {
            "run_id": "a" * 32,
            "restored": [{"path": r"X:\Music\Argent - Hold Your Head Up.mp3"}],
            "left_out": [],
            "undo": {"arguments": {"run_id": "a" * 32}},
            "message": "1 approval given back: it is in Review's Approved queue, ready to write.",
        }

    def undo_rolled_back_approvals(self, run_id: str) -> dict[str, Any]:
        self.calls.append(("undo", {"run_id": run_id}))
        return {"undone_count": 1, "results": [{"path": "x", "state": "undone"}]}


def test_the_tool_is_listed_with_its_help_and_routes() -> None:
    entry = TOOLS_BY_KEY["rolled_back_approvals"]
    assert (entry.name, entry.group, entry.opens) == (TOOL_NAME, "tags", "run")
    assert entry.writes is True and entry.help_topic in TOPIC_CARDS
    assert isinstance(ADAPTERS["rolled_back_approvals"], RolledBackApprovalsTool)
    # A read-only desktop routes the preview, the give-back and its Undo to the server.
    assert {
        name: _OPERATIONS[name]
        for name in (
            "preview_rolled_back_approvals",
            "execute_rolled_back_approvals",
            "undo_rolled_back_approvals",
        )
    } == {
        "preview_rolled_back_approvals": "review.rolled_back_approvals.preview",
        "execute_rolled_back_approvals": "review.rolled_back_approvals.execute",
        "undo_rolled_back_approvals": "review.rolled_back_approvals.undo",
    }


def test_the_rows_preview_give_back_and_undo() -> None:
    tool = RolledBackApprovalsTool()
    service = _Service()
    audit = tool.audit(service, lambda *_args: None, lambda: False)

    states = [(row.cells[-1], row.selectable) for row in audit.rows]
    assert states == [
        ("Approval can be given back", True),
        ("Left out", False),
        (NOT_IN_LIBRARY, False),
    ]
    assert audit.found == 1 and audit.headline == "1 approval can be given back"
    assert audit.rows[0].cells[2] == "Hold Your Head Up · Argent · All Together Now (1972)"
    assert audit.rows[1].why == "A newer decision."

    preview = tool.preview(service, audit.rows)
    assert service.calls[-1] == ("preview", {"record_ids": [1978]})
    assert preview.count == 1 and preview.spec is not None
    assert preview.spec.title == "Give back 1 approval"
    assert "no file is written" in preview.spec.summary
    [row] = preview.spec.rows
    assert (row.before, row.after.split(":")[0]) == ("Marked as used", "Approved, ready to write")

    applied = tool.apply(service, preview, lambda *_args: None)
    assert service.calls[-1] == (
        "execute",
        {
            "confirmation_id": "c" * 64,
            "record_ids": [1978],
            "progress": service.calls[-1][1]["progress"],
        },
    )
    assert applied.undo_operation_id == "a" * 32 and applied.count == 1

    undone = tool.undo(service, "a" * 32)
    assert service.calls[-1] == ("undo", {"run_id": "a" * 32})
    assert not isinstance(undone, str) and undone.message.startswith("Undone: 1 approval")


@pytest.mark.parametrize("undoable", [True, False])
def test_the_run_id_is_kept_whenever_the_result_offers_undo(undoable: bool) -> None:
    """Also when the journal could not be read, so nothing is listed as given back."""

    run_id = "a" * 32

    class Unclear(_Service):
        def execute_rolled_back_approvals(self, **_arguments: Any) -> dict[str, Any]:
            return {
                "status": "partial" if undoable else "left_out",
                "run_id": run_id,
                "restored": [],
                "left_out": [_item(1978, "a.mp3", "unclear", "Not known.")],
                "undo": {"arguments": {"run_id": run_id}} if undoable else None,
                "message": "It is not known.",
            }

    tool, service = RolledBackApprovalsTool(), Unclear()
    preview = tool.preview(service, tool.audit(service, lambda *_a: None, lambda: False).rows)
    applied = tool.apply(service, preview, lambda *_args: None)
    assert applied.undo_operation_id == (run_id if undoable else None)
    assert tool.undo_spec(applied).title == "Undo 1 approval"


def test_the_notice_offers_the_tool_and_goes_with_nothing_to_give_back(
    qtbot: Any, tmp_path: Path
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    try:
        notice = {"count": 17, "title": TOOL_NAME, "text": "17 approvals were marked as used."}
        window.banners.rolled_back_approvals(notice, window.open_rolled_back_approvals)
        banner = window.banners.banner(ROLLED_BACK_APPROVALS_KEY)
        assert banner is not None and banner.tone == "info"
        button = banner.findChild(QPushButton, "rolledBackApprovalsShowButton")
        assert button is not None and button.text() == "Show the files…"

        # An empty database has none: the startup read takes the notice away.
        window.check_rolled_back_approvals()
        qtbot.waitUntil(lambda: not window._rolled_back_approvals_runner.busy, timeout=10_000)
        qtbot.waitUntil(
            lambda: window.banners.banner(ROLLED_BACK_APPROVALS_KEY) is None, timeout=10_000
        )

        window.open_rolled_back_approvals()
        assert window.navigation.currentRow() == Workspace.TOOLS
        page = window.tools_workspace.run_page
        assert page.adapter is not None and page.adapter.key == "rolled_back_approvals"
    finally:
        window.close()


def test_approval_and_undo_only_describe_database_changes(qtbot: Any) -> None:
    from beatneat.ui.tool_run import ToolRunPage

    service = _Service()
    specs: list[Any] = []
    page = ToolRunPage(lambda: service, confirm=lambda _, spec: specs.append(spec) is None)
    qtbot.addWidget(page)
    page.open_tool(RolledBackApprovalsTool(), last_audit=None)
    for button in (page.audit_button, page.preview_button):
        button.click()
        qtbot.waitUntil(lambda: not page.busy)
    page.apply_button.click()
    progress = page.progress_label.text()
    qtbot.waitUntil(lambda: not page.busy)
    page.undo_button.click()
    undo_progress = page.progress_label.text()
    qtbot.waitUntil(lambda: not page.busy)
    assert [name for name, _ in service.calls if name != "preview"] == ["execute", "undo"]
    assert [(spec.eyebrow, spec.kind) for spec in specs] == [
        ("Changes BeatNeat's library", "change"),
        ("Changes BeatNeat's library", "change"),
    ]
    assert "approvals" in progress and "approvals" in undo_progress
