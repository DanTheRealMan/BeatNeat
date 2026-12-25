"""0.9.9: what a tool can say about itself on the shared page.

Where its Undo is, whether ticking everything makes sense, what its confirmation lists, how Apply
is named for the chosen scope, and which view of the window comes next. Everything is synthetic.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel, QPushButton, QWidget
from tests.ui.test_v099a_tool_page import _LabelTool, _Service
from tests.ui.tool_pages import apply, audit, idle, open_page

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.tool_model import ApplyOutcome, NextStep, PreviewOutcome, ToolOption, review_place
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tool_steps import PAGE_DONE
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationPanel


def _words(widget: QWidget) -> str:
    """Every word the page shows or explains."""

    shown = (*widget.findChildren(QLabel), *widget.findChildren(QPushButton))
    return " ".join(f"{item.text()} {item.toolTip()}" for item in shown)


class _ArtistTool(_LabelTool):
    """Synthetic: it changes one item at a time, and only its page can take that back."""

    key = "example_artists"
    touches = ("plex", "undo_here")
    tick_all = False
    item_heading = "Artist"
    options = (ToolOption("merge", "Merge them", "Joins the items."),)

    def apply_label(self, count: int, query: Mapping[str, Any]) -> str:
        return f"{'Merge' if query.get('merge') else 'Repair'} {count}"

    def preview(self, service: Any, rows: Any, *, query: Any = None) -> PreviewOutcome:
        planned = super().preview(service, rows, query=query)
        assert planned.spec is not None
        listed = tuple(ChangeRow("Velvet Harbor", "Name", "Velvet Harbour", "x") for _ in rows)
        return replace(planned, spec=replace(planned.spec, rows=listed))


def _bar(page: ToolRunPage) -> Any:
    assert page._view is not None
    return page._view.shell.bar


def test_a_tool_says_that_only_its_page_has_the_undo(qtbot: Any) -> None:
    page, _specs = open_page(qtbot, _Service(), _ArtistTool())
    assert page._view is not None
    shell = page._view.shell
    chip = shell.header.touches.chips[-1]
    assert (chip.text(), chip.toolTip()) == ("Can be undone", "Undo is only on this page.")
    assert page._view._facts(page.current_step())[PAGE_DONE] == "Undo on this page"
    audit(qtbot, page, 5)
    apply(qtbot, page, ["track 0001"])
    assert shell.bar.done.isVisible() and page.undo_button.isEnabled()
    assert shell.bar.done.hint_label.text() == "Undo is only on this page."
    assert "Activity" not in _words(shell)

    # The next tool on the same page has its own answer.
    page.open_tool(_LabelTool(), last_audit=None)
    assert shell.bar.done.hint_label.text() == "Undo is also in Activity."
    assert page._view._facts(page.current_step())[PAGE_DONE] == "Undo here and in Activity"


def test_a_tool_that_changes_one_item_at_a_time_has_no_tick_all(qtbot: Any) -> None:
    page, _specs = open_page(qtbot, _Service(), _ArtistTool())
    audit(qtbot, page, 5)
    assert not _bar(page).all_button.isVisible()
    page.open_tool(_LabelTool(), last_audit=None)
    audit(qtbot, page, 5)
    assert _bar(page).all_button.isVisible()


@pytest.mark.parametrize(("tool", "heading"), [(_ArtistTool, "Artist"), (_LabelTool, "Track")])
def test_the_confirmation_names_what_its_list_holds(qtbot: Any, tool: Any, heading: str) -> None:
    page, specs = open_page(qtbot, _Service(), tool())
    audit(qtbot, page, 5)
    apply(qtbot, page, ["track 0000", "track 0001"])
    assert len(specs) == 1
    spec = replace(
        specs[0],
        rows=tuple(
            ChangeRow(f"Velvet Harbor {number}", "Name", "old", "new") for number in range(2)
        ),
    )
    dialog = WriteConfirmationPanel(spec)
    qtbot.addWidget(dialog)
    header = dialog.table.horizontalHeaderItem(0)
    assert header is not None and header.text() == heading


def test_apply_can_be_named_for_the_chosen_scope(qtbot: Any) -> None:
    page, _specs = open_page(qtbot, _Service(), _ArtistTool())
    audit(qtbot, page, 5)
    page.set_checked(["track 0001"])
    assert page.apply_button.text() == "Repair 1"
    merge = page.option_checkbox("merge")
    assert merge is not None
    merge.setChecked(True)
    audit(qtbot, page, 5)
    page.set_checked(["track 0001"])
    assert page.apply_button.text() == "Merge 1"

    class Counting(_LabelTool):
        def apply_label(self, count: int) -> str:
            return f"Mend {count}"

    page.open_tool(Counting(), last_audit=None)
    audit(qtbot, page, 5)
    page.set_checked(["track 0001", "track 0002"])
    assert page.apply_button.text() == "Mend 2", "the number alone still works"


class _ApprovingTool(_LabelTool):
    """Synthetic: what it gave back waits in Review."""

    def apply(self, service: Any, preview: PreviewOutcome, progress: Any) -> ApplyOutcome:
        outcome = super().apply(service, preview, progress)
        step = NextStep("Open Approved in Review", place=review_place("approved"))
        return replace(outcome, next_step=step)


def _next_button(page: ToolRunPage) -> QPushButton:
    assert page._view is not None
    buttons = page._view.shell.outcome.findChildren(QPushButton)
    return next(button for button in buttons if button.text() == "Open Approved in Review")


def test_a_finished_write_can_lead_to_a_view_of_the_window(qtbot: Any) -> None:
    page, _specs = open_page(qtbot, _Service(), _ApprovingTool())
    asked: list[object] = []
    tools: list[str] = []
    page.place_requested.connect(asked.append)
    page.open_requested.connect(tools.append)
    audit(qtbot, page, 5)
    apply(qtbot, page, ["track 0001"])
    _next_button(page).click()
    assert asked == [review_place("approved")] and not tools


def test_the_window_shows_review_with_its_approved_proposals(qtbot: Any, tmp_path: Path) -> None:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(int(Workspace.TOOLS))
    page = window.tools_workspace.run_page
    page.place_requested.emit(review_place("approved"))
    assert window.navigation.currentRow() == int(Workspace.REVIEW)
    assert window._review_state_filter == "approved"
    assert window.review_page.review_queue_tabs.currentIndex() == 0
    idle(qtbot, page)
