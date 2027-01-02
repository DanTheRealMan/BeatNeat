"""0.8.63: Tools > Give back lost approvals (until 0.9.8: Approvals put back by a failed Apply),
and the one-line notice.

The page lists the files whose approvals a failed Apply marked as used although it put the files
back (``review.rolled_back_approvals.preview``), gives the ticked ones back after one
confirmation and undoes it; a file in doubt is shown with its reason and cannot be ticked, and
a file no longer in the library is listed apart with no action. The notice is information, not a
failure: Home's Configuration and health carries it, and Show the files… opens the tool.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QApplication, QPushButton
from tests.ui.tool_pages import headers, idle, open_page

from beatneat.automation.rolled_back_approval_operations import NOT_IN_LIBRARY, TOOL_NAME
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.help_cards import TOPIC_CARDS
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.rolled_back_approvals_tool import RolledBackApprovalsTool
from beatneat.ui.theme import stylesheet_for_theme
from beatneat.ui.tool_catalog import ADAPTERS, TOOLS_BY_KEY
from beatneat.ui.tool_model import review_place
from beatneat.ui.tool_page_view import on_new_page
from beatneat.ui.tool_server_service import _OPERATIONS
from beatneat.ui.tool_steps import PAGE_DONE
from beatneat.ui.window_banners import ROLLED_BACK_APPROVALS_KEY

_APPROVED = {
    "title": "Hold Your Head Up",
    "artist": "Argent",
    "album": "All Together Now",
    "date": "1972",
    "genre": None,
}


_PUT_BACK = {
    "kind": "failed_batch",
    "batch_operation_id": "b" * 32,
    "member_position": 6,
    "member_count": 23,
    "failed_position": 18,
    "put_back_at": "2026-03-12T18:00:00+00:00",
}


def _item(record_id: int, path: str, reason: str, text: str) -> dict[str, Any]:
    return {
        "record_id": record_id,
        "decision_id": f"decision-{record_id}",
        "path": path,
        "title": "Hold Your Head Up",
        "artist": "Argent",
        "approved": _APPROVED,
        "decided_at": "2026-03-11T18:00:00+00:00",
        "put_back": _PUT_BACK,
        "reason": reason,
        "reason_text": text,
    }


class _Service:
    """The operations' answers, recorded."""

    def __init__(self, more: list[dict[str, Any]] | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.more = more or []
        self.given: set[int] = set()

    def preview_rolled_back_approvals(self, **arguments: Any) -> dict[str, Any]:
        self.calls.append(("preview", arguments))
        asked = arguments.get("record_ids")

        def listed(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
            """The named records (None: all), without what was given back."""

            return [
                item
                for item in items
                if item["record_id"] not in self.given
                and (asked is None or item["record_id"] in asked)
            ]

        found = self._found()
        return {
            **{name: listed(found[name]) for name in ("items", "left_out", "not_in_library")},
            "confirmation_id": "c" * 64,
        }

    def _found(self) -> dict[str, list[dict[str, Any]]]:
        return {
            "items": [
                _item(
                    1978,
                    r"X:\Music\Argent - Hold Your Head Up.mp3",
                    "failed_batch",
                    "A Bulk Apply wrote it and put it back.",
                ),
                *self.more,
            ],
            "left_out": [_item(7, r"X:\Music\b.mp3", "newer_decision", "A newer decision.")],
            "not_in_library": [
                _item(1601, r"X:\Music\c.mp3", "unavailable", f"{NOT_IN_LIBRARY}: removed.")
            ],
        }

    def execute_rolled_back_approvals(self, **arguments: Any) -> dict[str, Any]:
        self.calls.append(("execute", arguments))
        self.given = {1978}
        return {
            "run_id": "a" * 32,
            "restored": [{"record_id": 1978, "path": r"X:\Music\Argent - Hold Your Head Up.mp3"}],
            "left_out": [],
            "undo": {"arguments": {"run_id": "a" * 32}},
            "message": "1 approval given back: it is in Review's Approved queue, ready to write.",
        }

    def undo_rolled_back_approvals(self, run_id: str) -> dict[str, Any]:
        self.calls.append(("undo", {"run_id": run_id}))
        self.given = set()
        return {"undone_count": 1, "results": [{"path": "x", "state": "undone"}]}


def test_the_tool_keeps_its_help_and_routes_in_review() -> None:
    from beatneat.ui.tool_places import TOOL_PLACES

    assert TOOL_PLACES["rolled_back_approvals"].page == "review"
    entry = TOOLS_BY_KEY["rolled_back_approvals"]
    assert (entry.name, entry.group, entry.opens) == (TOOL_NAME, "tags", "run")
    assert entry.name == "Give back lost approvals"
    assert "Approvals put back by a failed Apply" in entry.search_aliases  # the old name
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

    assert [(row.left_out, row.selectable) for row in audit.rows] == [
        ("", True),
        ("Something newer", False),
        ("No longer in the Library", False),
    ]
    assert audit.found == 1 and audit.headline == "1 approval can be given back"
    assert audit.counts == {"give_back": 1, "left_out": 1, "not_in_library": 1}
    assert audit.rows[0].cells == (
        "Hold Your Head Up · Argent",
        "All Together Now (1972)",
        "Put back, file 6 of 23",
    )
    assert tool.why(audit.rows[1]).text == "A newer decision."

    preview = tool.preview(service, audit.rows)
    assert service.calls[-1] == ("preview", {"record_ids": [1978]})
    assert preview.count == 1 and preview.spec is not None
    assert preview.spec.title == "Give back 1 approval"
    assert "No file is written" in preview.spec.summary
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
    assert applied.written == ("1978:decision-1978",)
    assert applied.next_step is not None and applied.next_step.place is not None
    assert applied.next_step.place.value("state") == review_place("approved").value("state")
    assert applied.next_step.place.value("paths") == (r"X:\Music\Argent - Hold Your Head Up.mp3",)

    undone = tool.undo(service, "a" * 32)
    assert service.calls[-1] == ("undo", {"run_id": "a" * 32})
    assert not isinstance(undone, str)
    assert undone.message == "1 approval is marked as used again. No file was written."


def test_another_approval_than_the_list_showed_is_left_out() -> None:
    tool = RolledBackApprovalsTool()
    second = _item(12, r"X:\Music\d.mp3", "failed_batch", "A Bulk Apply wrote it and put it back.")

    class Newer(_Service):
        def preview_rolled_back_approvals(self, **arguments: Any) -> dict[str, Any]:
            found = super().preview_rolled_back_approvals(**arguments)
            ids = arguments.get("record_ids")
            if ids is not None:  # planned: one of them has another approval by now
                found["items"] = [
                    {**item, "approved": {**_APPROVED, "album": "Another"}}
                    if item["record_id"] == 12
                    else item
                    for item in found["items"]
                    if item["record_id"] in ids
                ]
            return found

    service = Newer([second])
    rows = tool.audit(service, lambda *_args: None, lambda: False).rows
    preview = tool.preview(service, rows)
    assert service.calls[-1] == ("preview", {"record_ids": [1978]})
    assert preview.count == 1 and preview.spec is not None
    assert preview.spec.problems == (
        "1 approval is no longer the one the list shows, so it is left out. Check again.",
    )
    only = tool.preview(service, [row for row in rows if row.key.startswith("12:")])
    assert only.spec is None and "no longer the one the list shows" in only.message


def test_the_pane_tells_what_happened_to_the_file() -> None:
    tool = RolledBackApprovalsTool()
    audit = tool.audit(_Service(), lambda *_args: None, lambda: False)
    why = tool.why(audit.rows[0])
    assert why.title == "Hold Your Head Up" and why.path.endswith("Hold Your Head Up.mp3")
    assert why.text.startswith("You approved these values on ")
    assert (
        " an Apply of 23 files wrote this one as file 6, stopped at file 18 and put this one "
        "back from its backup. The approval stayed marked as used."
    ) in why.text
    assert [(name, change.now, change.after) for name, change in why.changes] == [
        ("Album", "", "All Together Now")
    ]
    assert why.facts == (("Album date", "1972"),)
    assert "exactly its bytes from before the Apply" in why.note
    assert audit.read_note.startswith("From one Apply on ")
    assert audit.read_note.endswith(" that stopped at file 18. This check wrote nothing.")

    # An interrupted Apply has no place in a list of files, and a second Apply no single story.
    interrupted = {"kind": "recovered", "put_back_at": _PUT_BACK["put_back_at"]}
    service = _Service(more=[{**_item(8, "d.mp3", "recovered", ""), "put_back": interrupted}])
    audit = tool.audit(service, lambda *_args: None, lambda: False)
    assert audit.rows[1].cells[2] == "Put back after an interruption"
    assert "because the Apply that wrote it was interrupted" in tool.why(audit.rows[1]).text
    assert (
        audit.read_note
        == "Found 4 files in the record of earlier writes. This check wrote nothing."
    )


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
        button.click()
        assert window.tools_workspace.place()[0] == "tool:rolled_back_approvals"

        # An empty database has none: the startup read takes the notice away.
        window.check_rolled_back_approvals()
        qtbot.waitUntil(lambda: not window._rolled_back_approvals_runner.busy, timeout=10_000)
        qtbot.waitUntil(
            lambda: window.banners.banner(ROLLED_BACK_APPROVALS_KEY) is None, timeout=10_000
        )

        window.open_rolled_back_approvals()
        assert window.navigation.currentRow() == Workspace.REVIEW
        page = window.tools_workspace.current_moved_page()
        assert page.adapter is not None and page.adapter.key == "rolled_back_approvals"
    finally:
        window.close()


def test_giving_back_and_its_undo_only_change_beatneats_records(qtbot: Any) -> None:
    held = threading.Event()

    class Held(_Service):
        """Each change waits until the page's words for it were read."""

        def execute_rolled_back_approvals(self, **arguments: Any) -> dict[str, Any]:
            assert held.wait(20)
            return super().execute_rolled_back_approvals(**arguments)

        def undo_rolled_back_approvals(self, run_id: str) -> dict[str, Any]:
            assert held.wait(20)
            return super().undo_rolled_back_approvals(run_id)

    def let_go(text: str) -> None:
        try:
            qtbot.waitUntil(lambda: text in shell.run_line.title_label.text())
        finally:
            held.set()

    service = Held()
    page, specs = open_page(qtbot, service, RolledBackApprovalsTool())
    shell = page._view.shell
    assert on_new_page(page.adapter)
    assert shell.steps.facts[0].text() == "The record of earlier writes"
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    headline = shell.summary.headline_label.text()
    assert headline == "1 approved file shows as written, though nothing was written"
    chips = page._view.chips["show"]
    assert {chip.value: chips.count(chip.value) for chip in chips.chips} == {
        "give_back": 1,
        "left_out": 1,
        "not_in_library": 1,
    }
    assert headers(page)[1:] == ["Track", "Approved", "What happened"]
    assert page.apply_button.text() == "Give back 1 approval…"

    page.apply_button.click()
    let_go("Putting back approvals")
    idle(qtbot, page, lambda: page.current_step() == PAGE_DONE)
    message = shell.outcome.message_label.text()
    assert message.startswith("1 approval given back. It waits in Review's Approved queue.")
    assert [button.text() for button in shell.outcome.buttons] == ["Open Approved in Review"]
    # Only that file is looked at again; Activity does not list a give-back, so nothing says so.
    looked = [arguments.get("record_ids") for name, arguments in service.calls if name == "preview"]
    assert looked[0] is None and looked[-1] == [1978] and None not in looked[1:]
    assert chips.count("give_back") == 0 and len(page.rows) == 2
    assert "Activity" not in " ".join(fact.text() for fact in shell.steps.facts) + message
    held.clear()
    page.undo_button.click()
    let_go("Marking the approvals as used again")
    idle(qtbot, page, lambda: any(name == "undo" for name, _ in service.calls))
    assert [name for name, _ in service.calls if name != "preview"] == ["execute", "undo"]
    assert chips.count("give_back") == 1 and len(page.rows) == 3
    assert [(spec.eyebrow, spec.kind) for spec in specs] == [
        ("Changes BeatNeat's library", "change"),
        ("Changes BeatNeat's library", "change"),
    ]


def test_two_approvals_of_one_file_keep_their_own_rows(qtbot: Any) -> None:
    older = _item(1978, r"X:\Music\Argent - Hold Your Head Up.mp3", "newer_decision", "Newer.")

    class Twice(_Service):
        def _found(self) -> dict[str, list[dict[str, Any]]]:
            found = super()._found()
            found["left_out"].append({**older, "decision_id": "older"})
            return found

    page, _specs = open_page(qtbot, Twice(), RolledBackApprovalsTool())
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    assert sorted(row.key for row in page.rows if row.key.startswith("1978:")) == [
        "1978:decision-1978",
        "1978:older",
    ]
    assert page._view.chips["show"].count("left_out") == 2


@pytest.fixture
def app_look(qtbot: Any) -> Iterator[None]:
    app = QApplication.instance()
    assert isinstance(app, QApplication)
    register_bundled_fonts()
    app.setStyleSheet(stylesheet_for_theme("light", "medium"))
    yield
    app.setStyleSheet("")


def test_the_approved_values_have_room(qtbot: Any, tmp_path: Path, app_look: None) -> None:
    """With the table as the app shows it (it keeps its layout), in the usual window."""

    long = _item(12, r"X:\Music\d.mp3", "failed_batch", "A Bulk Apply wrote it and put it back.")
    long["approved"] = {**_APPROVED, "title": "Lantern Song", "album": "The Paper Moons"}
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    page, _specs = open_page(
        qtbot, _Service([long]), RolledBackApprovalsTool(), session_factory=factory
    )
    page.resize(1040, 640)
    page.show()
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    table = page.table
    assert headers(page)[2] == "Approved"
    qtbot.waitUntil(lambda: table.columnWidth(2) > table.columnWidth(3))
    words = [table.item(row, 2).text() for row in range(table.rowCount())]
    assert "Lantern Song · The Paper Moons (1972)" in words
    metrics = table.fontMetrics()
    assert max(metrics.horizontalAdvance(text) for text in words) < table.columnWidth(2)


def test_nothing_to_give_back_says_so(qtbot: Any) -> None:
    class Nothing(_Service):
        def preview_rolled_back_approvals(self, **_arguments: Any) -> dict[str, Any]:
            return {"items": [], "left_out": [], "not_in_library": [], "confirmation_id": None}

    page, _specs = open_page(qtbot, Nothing(), RolledBackApprovalsTool())
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    headline = page._view.shell.summary.headline_label.text()
    assert headline == "No approval needs giving back"
    assert not page.apply_button.isEnabled()
