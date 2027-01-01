"""0.9.9: the shared tool page with the redesigned look (a tool's ``page_style = "scope"``).

Apply has no Preview button before it: it asks whether the window may write, plans exactly the
ticked changes (with Cancel), asks once and writes. Everything is synthetic: a made-up tool over
a fake service that records its calls.
"""

from __future__ import annotations

import ast
import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QPushButton
from tests.ui.test_v098f1_tool_page_writes import _Blocker, _Tool
from tests.ui.tool_pages import apply, audit, cell, idle, open_page, preview, row_of

from beatneat.ui.tool_model import (
    ApplyOutcome,
    AuditOutcome,
    Change,
    NextStep,
    PreviewOutcome,
    ToolAction,
    ToolFilter,
    ToolRow,
    Why,
)
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tool_steps import PAGE_APPLY, PAGE_CHECK, PAGE_DONE, PAGE_REVIEW, PAGE_SCOPE
from beatneat.ui.write_access_question import SameClick
from beatneat.ui.write_confirmation import WriteConfirmationSpec


class _Service:
    """Records what the page asks for. ``gate`` holds a plan until the test lets it go."""

    def __init__(self, count: int = 4) -> None:
        self.calls: list[str] = []
        self.count = count
        self.fixed: set[str] = set()
        self.gate = threading.Event()
        self.gate.set()
        self.planning = threading.Event()
        self.fail = ""


class _LabelTool:
    """Synthetic: files whose label is wrong. It changes files, with Undo."""

    page_style = "scope"
    key = "example_labels"
    name = "Example labels"
    description = "Finds labels an example left behind."
    help_topic = "tools"
    columns = ("File", "What changes")
    change_column = "What changes"
    why_column = ""
    noun = "file"
    touches = ("files", "undo")
    cancellable = False
    has_full_tool = False
    takes_query = True
    rows_are_files = False
    actions = (ToolAction("journal", "Show earlier changes", "Reads.", reads_only=True),)
    filters = (
        ToolFilter(
            "state",
            "Show",
            kind="chips",
            choices=(("To repair", "repair"), ("Left out", "left")),
            match=lambda row, value: bool(row.left_out) == (value == "left"),
        ),
        ToolFilter(
            "find",
            "Find",
            live=True,
            match=lambda row, value: value.lower() in row.key,
        ),
    )

    def audit(
        self, service: _Service, progress: Any, is_cancelled: Callable[[], bool], *, query: Any
    ) -> AuditOutcome:
        service.calls.append("audit")
        if service.fail == "audit":
            raise RuntimeError("The folder is away.")
        rows = [
            ToolRow(
                f"track {number:04}",
                (f"track {number:04}", ""),
                "An example kept the old label.",
                change=Change("Best Of", "Paper Moons"),
            )
            for number in range(service.count)
            if f"track {number:04}" not in service.fixed
        ]
        rows.append(
            ToolRow("other", ("other", ""), "", selectable=False, left_out="changed since then")
        )
        return AuditOutcome(tuple(rows), f"{len(rows) - 1} to repair", "9 read", len(rows) - 1)

    def why(self, row: ToolRow) -> Why:
        return Why(row.key, "", row.why, (("Label", row.change or "none"),))

    def preview(
        self, service: _Service, rows: Sequence[ToolRow], *, query: Any = None
    ) -> PreviewOutcome:
        service.calls.append("preview " + ",".join(row.key for row in rows))
        service.planning.set()
        service.gate.wait(20)
        if service.fail == "preview":
            raise RuntimeError("The plan broke.")
        if service.fail == "refuse":
            return PreviewOutcome(None, 0, "No file can be changed now.")
        spec = WriteConfirmationSpec(
            title=f"Repair {len(rows)} files", summary="", rows=(), steps=("Write.",)
        )
        return PreviewOutcome(spec, len(rows), "Ready.", context=tuple(row.key for row in rows))

    def apply(self, service: _Service, preview: PreviewOutcome, progress: Any) -> ApplyOutcome:
        service.calls.append("apply " + ",".join(preview.context))
        if service.fail == "apply":
            raise RuntimeError("The disk is full.")
        service.fixed.update(preview.context)
        return ApplyOutcome(
            f"Repaired {preview.count} files.",
            "op-1",
            preview.count,
            lines=("Repaired.",),
            next_step=NextStep("Open Duplicate albums", "plex_duplicates"),
        )

    def undo(self, service: _Service, operation_id: str) -> str:
        service.calls.append(f"undo {operation_id}")
        service.fixed.clear()
        return "Undid the repair."

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        return WriteConfirmationSpec(title="Undo", summary="", rows=(), steps=("Write.",))


class _ReadTool(_LabelTool):
    """Synthetic: a tool that only reads."""

    key = "example_reader"
    name = "Example reader"
    writes = False
    touches = ("reads",)
    actions = ()


def _checked(qtbot: Any, service: _Service, **options: Any) -> tuple[ToolRunPage, list[Any]]:
    page, specs = open_page(qtbot, service, _LabelTool(), **options)
    page.audit_button.click()
    idle(qtbot, page, lambda: page.table.rowCount() > 0)
    return page, specs


def test_the_page_opens_with_the_new_look_and_says_what_to_do(qtbot: Any) -> None:
    page, _specs = open_page(qtbot, _Service(), _LabelTool())
    shell = page._view.shell  # type: ignore[union-attr]
    assert shell.isVisible() and not page.page_scroll.isVisible() and not page.footer.isVisible()
    assert page.steps is shell.steps and page.steps.names == (
        "Scope",
        "Check",
        "Review",
        "Apply",
        "Done",
    )
    assert page.current_step() == PAGE_SCOPE
    assert page.title_label.text() == "Example labels"
    assert [chip.text() for chip in shell.header.touches.chips] == [
        "Changes files",
        "Undo keeps backups",
    ]
    # Apply is in view from the start, off, and says why beside it.
    assert page.apply_button.isVisible() and not page.apply_button.isEnabled()
    assert shell.bar.why_label.isVisible() and shell.bar.why_label.text()
    assert page.audit_button.text() == "Check"
    assert not page.preview_button.isVisible()
    # No word of the older look is left on it.
    words = " ".join(
        widget.text()
        for widget in (*shell.findChildren(QLabel), *shell.findChildren(QPushButton))
        if widget.isVisible()
    )
    assert "udit" not in words and "Preview" not in words


def test_a_check_lists_the_changes_with_a_count_on_each_chip(qtbot: Any) -> None:
    page, _specs = _checked(qtbot, _Service())
    view = page._view
    assert view is not None
    chips = view.chips["state"]
    assert chips.count("repair") == 4 and chips.count("left") == 1
    assert page.current_step() == PAGE_REVIEW
    assert page.steps.fact(PAGE_CHECK) == "" or "read" in page.steps.fact(PAGE_CHECK).lower()
    assert cell(page, 0, 2) == "Best Of → Paper Moons"
    assert page.selection_label.text() == "4 of 4 chosen"
    assert page.apply_button.text() == "Apply to 4 files…" and page.apply_button.isEnabled()
    page.table.selectRow(0)
    assert view.why.title.text() == "track 0000"
    # The other chip: what is left out, with its reason, and nothing to apply.
    page.set_filter_values({"state": "left"})
    assert page.table.rowCount() == 1
    assert cell(page, 0, 2) == "Left out: changed since then"
    assert page.checked_rows() == [] and not page.apply_button.isEnabled()
    page.set_filter_values({"state": "repair"})
    assert len(page.checked_rows()) == 4


def test_apply_plans_asks_once_and_writes(qtbot: Any) -> None:
    service = _Service()
    page, specs = _checked(qtbot, service)
    wrote: list[str] = []
    opened: list[str] = []
    page.wrote.connect(wrote.append)
    page.open_requested.connect(opened.append)
    apply(qtbot, page, ["track 0000", "track 0002"])
    assert service.calls == [
        "audit",
        "preview track 0000,track 0002",
        "apply track 0000,track 0002",
    ]
    assert [spec.title for spec in specs] == ["Repair 2 files"] and wrote == ["example_labels"]
    assert page.current_step() == PAGE_DONE and "2" in page.steps.fact(PAGE_DONE)
    shell = page._view.shell  # type: ignore[union-attr]
    assert shell.outcome.message_label.text() == "Repaired 2 files."
    assert shell.outcome.property("outcome") == "ok"
    shell.outcome.buttons[0].click()
    assert opened == ["plex_duplicates"]
    # The result card opens the log; what was left unticked stays unticked.
    assert not page.lower_tabs.isVisible()
    shell.outcome.log_button.click()
    assert page.lower_tabs.isVisible() and "Repaired." in page.log.toPlainText()
    assert [row.key for row in page.rows][:2] == ["track 0001", "track 0003"]
    assert page.checked_rows() == [] and not page.apply_button.isEnabled()

    assert page.undo_button.isVisible() and page.undo_button.text() == "Undo 2 changes…"
    page.undo_button.click()
    idle(qtbot, page, lambda: len(page.rows) == 5)
    assert service.calls[-1] == "undo op-1" and not page.undo_button.isVisible()


def test_cancel_in_the_confirmation_goes_back_to_review_with_the_ticks(qtbot: Any) -> None:
    service = _Service()
    answers = [False, True]
    page, specs = _checked(qtbot, service, confirm=lambda _spec: answers.pop(0))
    apply(qtbot, page, ["track 0001"])
    assert service.calls == ["audit", "preview track 0001"] and len(specs) == 1
    assert page.current_step() == PAGE_REVIEW and page._preview is None
    assert [row.key for row in page.checked_rows()] == ["track 0001"]
    assert "ticks" in page.message_label.text()
    # A plan is used once: the next click plans anew and asks again.
    page.apply_button.click()
    idle(qtbot, page, lambda: "track 0001" in service.fixed)
    assert service.calls[1:4] == ["preview track 0001", "preview track 0001", "apply track 0001"]
    assert len(specs) == 2


def test_cancel_while_the_change_is_planned_writes_nothing(qtbot: Any) -> None:
    service = _Service()
    page, specs = _checked(qtbot, service)
    service.gate.clear()
    page.apply_button.click()
    qtbot.waitUntil(service.planning.is_set)
    shell = page._view.shell  # type: ignore[union-attr]
    assert page.current_step() == PAGE_APPLY
    assert shell.run_line.isVisible() and shell.run_line.title_label.text() == "Planning 4 changes…"
    assert shell.run_line.property("writes") is not True
    # The ticks cannot change under a plan.
    page.table.setCurrentCell(0, 0)
    page.table.setFocus()
    QTest.keyClick(page.table, Qt.Key.Key_Space)
    assert len(page.checked_rows()) == 4
    assert page.cancel_button.isVisible()
    page.cancel_button.click()
    assert page.busy, "the plan ends at its next safe point"
    service.gate.set()
    idle(qtbot, page)
    assert service.calls == ["audit", "preview " + ",".join(f"track {n:04}" for n in range(4))]
    assert specs == [] and page.current_step() == PAGE_REVIEW and len(page.checked_rows()) == 4
    assert "Nothing was changed" in page.message_label.text()


def test_a_plan_for_other_ticks_is_never_asked_about(qtbot: Any) -> None:
    service = _Service()
    page, specs = _checked(qtbot, service)
    service.gate.clear()
    page.apply_button.click()
    qtbot.waitUntil(service.planning.is_set)
    page.set_checked(["track 0003"])
    service.gate.set()
    idle(qtbot, page)
    assert specs == [] and not any(call.startswith("apply") for call in service.calls)
    assert "changed while" in page.message_label.text() and page._preview is None


@pytest.mark.parametrize("fail", ["preview", "refuse", "apply"])
def test_a_plan_or_write_that_fails_says_so_in_red(qtbot: Any, fail: str) -> None:
    service = _Service()
    page, specs = _checked(qtbot, service)
    service.fail = fail
    page.apply_button.click()
    idle(qtbot, page)
    shell = page._view.shell  # type: ignore[union-attr]
    assert shell.outcome.property("outcome") == "danger" and not service.fixed
    assert len(specs) == (1 if fail == "apply" else 0) and page._preview is None
    assert page.current_step() == (PAGE_APPLY if fail == "apply" else PAGE_REVIEW)
    assert page.steps.stopped is (fail == "apply")
    service.fail = ""
    if fail == "apply":
        # Something may have been written: its files are left out until they are checked again.
        assert not page.apply_button.isEnabled() and not page.checked_rows()
        page.audit_button.click()
        idle(qtbot, page, page.apply_button.isEnabled)
    page.apply_button.click()
    idle(qtbot, page, lambda: bool(service.fixed))
    assert page.current_step() == PAGE_DONE


def test_a_check_that_fails_stops_the_rail_at_check(qtbot: Any) -> None:
    service = _Service()
    service.fail = "audit"
    page, _specs = open_page(qtbot, service, _LabelTool())
    page.audit_button.click()
    idle(qtbot, page)
    assert page.current_step() == PAGE_CHECK and page.steps.stopped
    assert "The folder is away." in page.message_label.text()
    assert page.message_label.text().startswith("The check stopped")
    service.fail = ""
    audit(qtbot, page, 5)
    assert not page.steps.stopped and not page.message_label.isVisible()


def _guarded(qtbot: Any, service: _Service) -> tuple[ToolRunPage, _Blocker, list[str]]:
    blocker, confirmed = _Blocker(), []

    def confirm(_parent: Any, spec: WriteConfirmationSpec) -> bool:
        confirmed.append(spec.title)
        return True

    page = ToolRunPage(lambda: service, confirm=confirm, write_blocker=blocker)
    qtbot.addWidget(page)
    page.resize(1200, 800)
    page.show()
    page.open_tool(_LabelTool(), last_audit=None)
    audit(qtbot, page, 5)
    return page, blocker, confirmed


def test_a_read_only_window_asks_at_the_click_before_it_plans(qtbot: Any) -> None:
    service = _Service()
    page, blocker, confirmed = _guarded(qtbot, service)
    notice = page._view.shell.notice  # type: ignore[union-attr]
    # Opening only says so; it asks nothing.
    assert notice.isVisible() and blocker.asked == []
    page.set_checked(["track 0001"])
    page.apply_button.click()
    assert blocker.asked == ["apply these changes"] and service.calls == ["audit"]
    assert not page.busy and confirmed == []
    # Once the window writes, the click repeats: it plans, asks and writes.
    blocker.read_only = False
    page.refresh_write_access()
    assert not notice.isVisible()
    blocker.retries.pop()()
    idle(qtbot, page, lambda: "track 0001" in service.fixed)
    assert service.calls[1:3] == ["preview track 0001", "apply track 0001"]
    assert confirmed == ["Repair 1 files"] and len(blocker.asked) == 1


def test_the_repeated_click_acts_only_on_the_same_ticks(qtbot: Any) -> None:
    service = _Service()
    page, blocker, confirmed = _guarded(qtbot, service)
    page.table.clearSelection()  # a list that gets the focus selects its first row
    page.set_checked(["track 0001"])
    page.apply_button.click()
    # The window compares what was clicked when it asked with what is there once it writes.
    click = blocker.retries.pop()
    assert isinstance(click, SameClick) and click.button == "Apply"
    clicked = click.targets()
    page.table.selectRow(0)
    page.table.clearSelection()
    assert click.targets() == clicked
    page.set_checked(["track 0002"])
    assert click.targets() != clicked
    assert service.calls == ["audit"] and confirmed == []


def test_the_notice_asks_only_when_its_button_is_pressed(qtbot: Any) -> None:
    page, blocker, _confirmed = _guarded(qtbot, _Service())
    notice = page._view.shell.notice  # type: ignore[union-attr]
    for _ in range(3):
        page.refresh_write_access()
    assert blocker.asked == []
    notice.switch_button.click()
    assert len(blocker.asked) == 1 and notice.isVisible()


def test_what_a_filter_hides_is_not_applied_and_keeps_its_tick(qtbot: Any) -> None:
    service = _Service()
    page, _specs = _checked(qtbot, service)
    page.set_filter_values({"find": "0002"})
    assert page.table.rowCount() == 1 and page.selection_label.text() == "1 of 1 chosen"
    page.apply_button.click()
    idle(qtbot, page, lambda: "track 0002" in service.fixed)
    assert service.calls[1:3] == ["preview track 0002", "apply track 0002"]
    page.set_filter_values({"find": ""})
    assert [row.key for row in page.checked_rows()] == ["track 0000", "track 0001", "track 0003"]
    page.set_filter_values({"find": "nowhere"})
    assert "nowhere" in page._empty_text()


def test_a_long_list_shows_in_pages_and_counts_every_tick(qtbot: Any) -> None:
    service = _Service(count=600)
    page, _specs = _checked(qtbot, service)
    assert page.table.rowCount() == 250 and page.results_pager.isVisible()
    assert page.selection_label.text() == "600 of 600 chosen"
    page._show_result_page(2)
    assert page.table.rowCount() == 100
    page.table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
    assert page.selection_label.text() == "599 of 600 chosen"
    page._show_result_page(0)
    assert len(page.checked_rows()) == 599
    shell = page._view.shell  # type: ignore[union-attr]
    shell.bar.all_button.click()
    assert len(page.checked_rows()) == 600
    shell.bar.all_button.click()
    assert page.checked_rows() == [] and not page.apply_button.isEnabled()


def test_a_reading_tool_has_no_apply_and_ends_at_review(qtbot: Any) -> None:
    page, _specs = open_page(qtbot, _Service(), _ReadTool())
    audit(qtbot, page, 5)
    assert page.steps.names == ("Scope", "Check", "Review")
    assert page.current_step() == PAGE_REVIEW
    assert not page.apply_button.isVisible() and page.table.isColumnHidden(0)
    page.apply_checked()
    assert not page.busy


def test_the_page_changes_its_look_with_the_tool_and_back(qtbot: Any) -> None:
    """A tool that has not moved keeps its five steps, on the same page and the same table."""

    service = _Service()
    service.name = "read"  # type: ignore[attr-defined]
    page, specs = open_page(qtbot, service, _Tool())
    table, classic = page.table, page.apply_button
    audit(qtbot, page, 2)
    page.set_origin("Duplicates")
    page.open_tool(_LabelTool(), last_audit=None)  # type: ignore[arg-type]
    assert page.table is table and page.apply_button is not classic
    assert page.back_button.text() == "Back to Duplicates" and page.table.rowCount() == 0
    apply(qtbot, _audited(qtbot, page, 5), ["track 0000"])

    page.open_tool(_Tool(), last_audit=None)  # type: ignore[arg-type]
    assert page.apply_button is classic and page.page_scroll.isVisible()
    assert page.footer.isVisible() and not page._view.shell.isVisible()  # type: ignore[union-attr]
    audit(qtbot, page, 2)
    preview(qtbot, page)
    page.apply_button.click()
    idle(qtbot, page)
    assert service.calls[-3:] == ["preview", "apply", "audit"] and len(specs) == 2
    backs: list[bool] = []
    page.back_requested.connect(lambda: backs.append(True))
    page.activateWindow()
    qtbot.waitUntil(page.isActiveWindow)
    page.table.setFocus()
    QTest.keyClick(page.table, Qt.Key.Key_Escape)
    page.open_tool(_LabelTool(), last_audit=None)  # type: ignore[arg-type]
    page.back_button.setFocus()
    QTest.keyClick(page.back_button, Qt.Key.Key_Escape)
    assert backs == [True, True], "each look answers Escape once"


def _audited(qtbot: Any, page: ToolRunPage, rows: int) -> ToolRunPage:
    audit(qtbot, page, rows)
    return page


class _CardTool(_LabelTool):
    """Synthetic: it needs a scope before it checks, and says what the scope covers."""

    key = "example_cards"
    filters = (
        ToolFilter(
            "scope",
            "What to check",
            kind="cards",
            choices=(("The whole library", "all"), ("One folder", "folder")),
            notes=("Every file", "A folder and its subfolders"),
        ),
        ToolFilter("folder", "Look in", browse="folder"),
    )

    def coverage(self, service: _Service, query: Any) -> str:
        service.calls.append(f"coverage {query['scope']}")
        return f"Covers {query['scope']}."


def test_changing_cards_keeps_the_reason_a_check_failed(qtbot: Any) -> None:
    service = _Service()
    service.fail = "audit"
    page, _ = open_page(qtbot, service, _CardTool())
    view = page._view
    assert view is not None
    cards = view.cards["scope"].cards
    cards["all"].button.click()
    page.audit_button.click()
    idle(qtbot, page)
    assert "The folder is away." in page.message_label.text()
    cards["folder"].button.click()
    qtbot.waitUntil(lambda: view.coverage.text() == "Covers folder.")
    assert page.message_label.isVisible() and "The folder is away." in page.message_label.text()


def test_nothing_is_checked_before_a_scope_is_chosen(qtbot: Any) -> None:
    service = _Service()
    page, _specs = open_page(qtbot, service, _CardTool())
    view = page._view
    assert view is not None
    assert not page.audit_button.isEnabled() and "Choose" in page.audit_button.toolTip()
    assert page.steps.fact(PAGE_SCOPE) == "Choose what to check"
    page.audit()
    assert not page.busy and service.calls == []
    QTest.mouseClick(view.cards["scope"].cards["all"], Qt.MouseButton.LeftButton)
    assert page.query()["scope"] == "all" and page.audit_button.isEnabled()
    assert page.steps.fact(PAGE_SCOPE) == "The whole library"
    qtbot.waitUntil(lambda: view.coverage.text() == "Covers all.")
    audit(qtbot, page, 5)
    assert service.calls == ["coverage all", "audit"]


def test_the_focus_follows_to_what_the_person_waits_for(qtbot: Any) -> None:
    service = _Service()
    page, _specs = open_page(qtbot, service, _LabelTool())
    page.activateWindow()
    qtbot.waitUntil(page.isActiveWindow)
    page.audit_button.setFocus()
    QTest.keyClick(page.audit_button, Qt.Key.Key_Return)
    idle(qtbot, page, lambda: page.table.rowCount() == 4)
    assert page.table.hasFocus() and page._selected_row() is not None
    page.apply_button.setFocus()
    QTest.keyClick(page.apply_button, Qt.Key.Key_Return)
    idle(qtbot, page, lambda: len(service.fixed) == 4)
    shell = page._view.shell  # type: ignore[union-attr]
    assert shell.outcome.hasFocus()


def test_every_row_keeps_its_key_and_the_table_reads_as_text(qtbot: Any) -> None:
    page, _specs = _checked(qtbot, _Service())
    row = row_of(page, "track 0002")
    item = page.table.item(row, 2)
    spoken = item.data(Qt.ItemDataRole.AccessibleTextRole)
    assert spoken == "Now Best Of, after Paper Moons"


_SOURCE = Path(__file__).resolve().parents[2] / "src" / "beatneat" / "ui"


def _calls(function: ast.FunctionDef) -> list[str]:
    """The page methods a function calls, in the order of the source."""

    found = [
        (node.lineno, node.col_offset, node.func.attr)
        for node in ast.walk(function)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "self"
    ]
    return [name for _line, _column, name in sorted(found)]


def test_apply_asks_for_writing_before_it_plans_and_the_view_never_writes() -> None:
    """The order the owner asked for: the read-only question at the click, the plan, the one
    confirmation, the write. The look itself reaches no service that writes."""

    tree = ast.parse((_SOURCE / "tool_run.py").read_text(encoding="utf-8"))
    page = next(
        node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "ToolRunPage"
    )
    methods = {node.name: node for node in page.body if isinstance(node, ast.FunctionDef)}
    click = _calls(methods["apply_checked"])
    assert click.index("_write_refused") < click.index("_blocked_write") < click.index("preview")
    planned = _calls(methods["_planned_result"])
    assert planned.index("_preview_current") < planned.index("_ready_to_apply")
    assert planned.index("_ready_to_apply") < planned.index("apply")
    write = _calls(methods["apply"])
    assert write.index("_write_refused") < write.index("_confirmed") < write.index("_start")
    after = write[write.index("_confirmed") :]
    assert {"_preview_current", "_blocked_write", "_write_refused"} <= set(after)
    # Every question goes through one door, so no other tool can open under it.
    assert [name for name, node in methods.items() if "_confirm" in _calls(node)] == ["_confirmed"]

    view = (_SOURCE / "tool_page_view.py").read_text(encoding="utf-8")
    assert "write_service" not in view and "_writer_for" not in view and "_confirm" not in view
    # The view's Apply is the page's guarded one, never the plain write.
    assert "apply_button.clicked.connect(page.apply_checked)" in view
