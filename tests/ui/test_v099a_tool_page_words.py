"""0.9.9: what the shared page says of a refusal, and of a check that did not end.

The redesigned pages have no Preview, so no refusal asks for one. A check that was paused,
cancelled or broken off never says that nothing was found. Everything is synthetic.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import Any

import pytest
from tests.ui.test_v099a_tool_page import _CardTool, _LabelTool, _Service
from tests.ui.tool_pages import apply, audit, idle, open_page

from beatneat.ui import tool_page_view
from beatneat.ui.tool_model import ApplyOutcome, AuditOutcome, PreviewOutcome, ToolRow
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW, PAGE_SCOPE


def _view(page: ToolRunPage) -> Any:
    assert page._view is not None
    return page._view


# Check again, never Preview again ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "shown"),
    [
        (
            "The write access changed meanwhile. Preview again.",
            "The write access changed meanwhile. Check again.",
        ),
        ("A file changed; preview again.", "A file changed; check again."),
        ("Close that program, then preview again.", "Close that program, then check again."),
        ("It changed. Preview the removal again.", "It changed. Check again."),
        ("Scan it and preview the playlist again.", "Scan it and check again."),
        # The word in any other sense stays.
        ("The next preview plans it again.", "The next preview plans it again."),
        ("It is not the preview. Again: no.", "It is not the preview. Again: no."),
        ("Nothing was written.", "Nothing was written."),
    ],
)
def test_a_refusal_asks_for_a_check(said: str, shown: str) -> None:
    assert tool_page_view.check_again_words(said) == shown


class _Refuses(_LabelTool):
    """Synthetic: a service refuses in the words it has for every caller."""

    def apply(self, service: _Service, preview: PreviewOutcome, progress: Any) -> ApplyOutcome:
        if service.fail == "server":
            raise ValueError("The write access changed meanwhile. Preview again.")
        return ApplyOutcome("Repaired 1.", "op-1", 1, problems=("1 changed; preview it again.",))


@pytest.mark.parametrize("fail", ["server", ""])
def test_what_a_service_refuses_is_said_in_the_page_s_words(qtbot: Any, fail: str) -> None:
    service = _Service()
    page, _specs = open_page(qtbot, service, _Refuses())
    audit(qtbot, page, 5)
    service.fail = fail
    apply(qtbot, page, ["track 0000", "track 0001"])
    text = page.message_label.text()
    assert "heck again" in text and "review" not in text
    assert "review" not in page.log.toPlainText()


# A check that did not end ------------------------------------------------------------------------


class _Stops(_CardTool):
    """Synthetic: its checks stop half way, with what ``found`` says."""

    cancellable = resumable = True
    found = 0
    listed = 0
    kept = 0

    def audit(  # type: ignore[override]
        self,
        service: _Service,
        progress: Any,
        is_cancelled: Callable[[], bool],
        *,
        query: Any,
        offset: int = 0,
    ) -> AuditOutcome:
        service.calls.append(f"audit {offset}")
        rows = [
            ToolRow(f"file {number}", (f"file {number}", ""), "", payload=number)
            for number in range(offset, offset + self.listed)
        ]
        rows += [
            replace(
                rows[0] if rows else ToolRow("", ("", ""), ""),
                key=f"kept {number}",
                selectable=False,
                left_out="nothing to do",
            )
            for number in range(self.kept)
        ]
        return AuditOutcome(
            tuple(rows),
            f"{self.found} to repair",
            "40 read",
            self.found,
            cancelled=True,
            next_offset=offset + 40,
            read=offset + 40,
            total=900,
        )


def _stopped(qtbot: Any, *, found: int = 0, listed: int = 0, kept: int = 0) -> Any:
    service, adapter = _Service(), _Stops()
    adapter.found, adapter.listed, adapter.kept = found, listed, kept
    page, _specs = open_page(qtbot, service, adapter)
    page.set_filter_values({"scope": "all"})
    page.audit_button.click()
    idle(qtbot, page, page._can_continue)
    return service, page


def test_a_paused_check_without_a_result_does_not_say_that_nothing_is_wrong(qtbot: Any) -> None:
    _service, page = _stopped(qtbot)
    assert page.headline_label.text() == "Nothing found so far"
    assert _view(page).empty_text() == "Nothing found so far"
    assert page.note_label.text() == "Paused after 40 of 900 · Continue goes on with item 41"
    assert page.steps.fact(PAGE_REVIEW) == "Not finished"
    page._cancel_now()
    assert page.note_label.text() == "Cancelled · Check starts over from the first item"
    assert page.steps.fact(PAGE_REVIEW) == "Not finished"


def test_a_paused_check_counts_everything_it_found(qtbot: Any) -> None:
    """It lists the first rows of a long result: the heading counts all of them."""

    _service, page = _stopped(qtbot, found=2400, listed=3)
    assert page.headline_label.text() == "2,400 found so far"
    assert "the 3 results listed so far stay" in page.note_label.text()
    assert page.steps.fact(PAGE_REVIEW) == "2,400 found"
    page.continue_button.click()
    idle(qtbot, page, lambda: len(page.rows) == 6)
    assert page.headline_label.text() == "4,800 found so far"


def test_a_paused_check_that_lists_only_what_stays_says_so(qtbot: Any) -> None:
    _service, page = _stopped(qtbot, kept=2)
    assert page.headline_label.text() == "Nothing to change so far"


def test_a_check_that_breaks_off_leaves_no_older_nothing_found(qtbot: Any) -> None:
    service = _Service(0)

    class _Clean(_LabelTool):
        def audit(self, service: Any, *args: Any, query: Any) -> AuditOutcome:
            found = super().audit(service, *args, query=query)
            return replace(found, rows=(), found=0)

    page, _specs = open_page(qtbot, service, _Clean())
    audit(qtbot, page, 0)
    idle(qtbot, page, lambda: page.steps.fact(PAGE_REVIEW) == "Nothing found")
    service.fail = "audit"
    page.audit_button.click()
    idle(qtbot, page, lambda: page.steps.stopped)
    assert page.current_step() == PAGE_CHECK
    assert page.steps.fact(PAGE_REVIEW) == "Not finished"


def test_a_paused_check_of_another_scope_starts_over(qtbot: Any) -> None:
    """Continue would mix two scopes: Check again starts over, and asks nothing."""

    service, page = _stopped(qtbot, found=3, listed=3)
    page.set_filter_values({"scope": "folder", "folder": "C:/Other"})
    assert not page.continue_button.isVisible()
    assert page.current_step() == PAGE_SCOPE and page.steps.fact(PAGE_CHECK) != "Paused"
    asked: list[Sequence[Any]] = []
    page._ask = lambda *question: asked.append(question) or False
    page.audit_button.click()
    checks = ["audit 0", "audit 0"]
    idle(qtbot, page, lambda: [call for call in service.calls if "audit" in call] == checks)
    assert asked == []
