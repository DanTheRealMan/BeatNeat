"""Tools > JRiver playlists: the repair's preview, confirmation, run and Undo (0.8.64)."""

from __future__ import annotations

from typing import Any

from beatneat.ui.jriver_playlists_tool import EXECUTE, PREVIEW, UNDO, WAITS, JRiverPlaylistsTool
from beatneat.ui.tool_catalog import TOOL_GROUPS


class Service:
    def __init__(self, preview: dict[str, Any]) -> None:
        self.preview = preview
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.runs: list[tuple[str, dict[str, Any], str]] = []

    def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((operation, arguments))
        if operation == PREVIEW:
            return self.preview
        if operation == UNDO:
            return {"status": "undone", "undone_count": 2, "left_alone": []}
        return {
            "repairs": [
                {
                    "operation_id": "c" * 32,
                    "follow_ups": [{"state": "COMPLETED"}],
                    "playlists": [{}, {}],
                }
            ]
        }

    def submit_operation_run(
        self, operation: str, arguments: dict[str, Any], *, transport: str
    ) -> dict[str, Any]:
        self.runs.append((operation, arguments, transport))
        return {"run_id": "d" * 32}


def _preview(status: str, confirmation: str | None) -> dict[str, Any]:
    return {
        "status": status,
        "confirmation_id": confirmation,
        "counts": {"stale_entries": 1, "playlists": 2, "replace": 1},
        "items": [
            {
                "playlist_id": 1001,
                "playlist_name": "Road trip",
                "position": 2,
                "removed_path": r"M:\Music\A\01.mp3",
                "target_path": r"M:\Music\A\01.flac",
                "action": "replace",
            }
        ],
        "smartlists": [{"name": "Top rated"}],
    }


def _progress(_done: int, _total: int | None, _text: str) -> None:
    return None


def test_the_tool_is_on_the_tools_page() -> None:
    keys = {entry.key for group in TOOL_GROUPS for entry in group.tools}
    assert "jriver_playlists" in keys


def test_a_ready_repair_is_confirmed_and_submitted_as_a_run() -> None:
    tool = JRiverPlaylistsTool()
    service = Service(_preview("ready", "a" * 32))
    audit = tool.audit(service, _progress, lambda: False)
    (row,) = audit.rows
    assert row.cells == ("Road trip", "2", "01.mp3", "01.flac") and row.selectable
    assert any("Smartlists, never touched: Top rated" in line for line in audit.lines)
    assert "Smartlist rules aren't read; check rules that name a folder yourself." in audit.lines
    assert audit.recent_undo is not None and audit.recent_undo.undo_operation_id == "c" * 32
    preview = tool.preview(service, audit.rows)
    assert preview.spec is not None and preview.spec.kind == "change"
    assert "Smartlists" in preview.spec.unchanged
    applied = tool.apply(service, preview, _progress)
    assert service.runs == [
        (EXECUTE, {"confirmation_id": "a" * 32, "all_removals": False}, "desktop")
    ]
    assert "Pause, Continue and" in applied.message
    undone = tool.undo(service, "c" * 32)
    assert service.calls[-1] == (UNDO, {"operation_id": "c" * 32})
    assert "Rebuilt 2 playlists" in undone.message
    assert tool.undo_spec(applied).kind == "change"


def test_an_unverified_build_shows_the_plan_but_offers_no_start() -> None:
    tool = JRiverPlaylistsTool()
    service = Service(_preview("waits_for_verification", None))
    audit = tool.audit(service, _progress, lambda: False)
    assert audit.read_note == WAITS
    assert not audit.rows[0].selectable
    preview = tool.preview(service, audit.rows)
    assert preview.spec is None and preview.message == WAITS
    assert service.runs == []


def test_all_past_removals_can_be_checked_again() -> None:
    tool = JRiverPlaylistsTool()
    service = Service(_preview("ready", "a" * 32))
    query = {"removals": "all"}
    audit = tool.audit(service, _progress, lambda: False, query=query)
    assert service.calls[0] == (PREVIEW, {"all_removals": True})
    preview = tool.preview(service, audit.rows, query=query)
    tool.apply(service, preview, _progress)
    assert service.runs[-1][1] == {"confirmation_id": "a" * 32, "all_removals": True}
    assert [choice for _label, choice in tool.filters[0].choices] == ["since_last_repair", "all"]


def test_repair_click_requires_consent_for_the_exact_preview(qtbot: Any) -> None:
    from beatneat.ui.tool_run import ToolRunPage

    service = Service(_preview("ready", "a" * 32))
    asked: list[Any] = []

    def confirm(_parent: Any, spec: Any) -> bool:
        asked.append(spec)
        if len(asked) == 2:
            # A replacement preview while the modal question is open invalidates consent.
            page._preview = None
        return len(asked) > 1

    page = ToolRunPage(lambda: service, confirm=confirm)
    qtbot.addWidget(page)
    page.open_tool(JRiverPlaylistsTool(), last_audit=None)
    for button in (page.audit_button, page.preview_button, page.apply_button):
        assert button.isEnabled()
        button.click()
        qtbot.waitUntil(lambda: not page.busy)
    assert service.runs == [] and len(asked) == 1
    assert asked[0].eyebrow == "Changes JRiver's playlists"
    # 0.9.8: a button named for its action ("Repair…") is not called Apply when declined.
    assert page.message_label.text() == "Cancelled · nothing was changed."
    page.apply_button.click()
    qtbot.waitUntil(lambda: not page.busy)
    assert len(asked) == 2 and service.runs == []
    assert "preview changed" in page.message_label.text()
    for button in (page.preview_button, page.apply_button):
        button.click()
        qtbot.waitUntil(lambda: not page.busy)
    assert len(asked) == 3
    assert service.runs == [
        (EXECUTE, {"confirmation_id": "a" * 32, "all_removals": False}, "desktop")
    ]
