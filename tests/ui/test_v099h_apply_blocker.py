"""0.9.9: a tool can hold Apply back with its own reason (``apply_blocker(rows, total)``).

A change that takes everything it found or nothing keeps the button off until every row is
ticked. The bar and the refusal of a click use the same words. Everything is synthetic.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest
from tests.ui.test_v098f1_tool_page_writes import _Blocker
from tests.ui.test_v099a_tool_page import _LabelTool, _Service
from tests.ui.tool_pages import idle, open_page

from beatneat.ui import review_messages as labels
from beatneat.ui.tool_model import ToolRow
from beatneat.ui.tool_run import ToolRunPage

ALL_OR_NONE = "The repair takes all 4 files or none."


class _AllOrNone(_LabelTool):
    """Synthetic: a repair that can't leave a file out."""

    key = "example_all_or_none"

    def __init__(self) -> None:
        self.asked: list[tuple[int, int]] = []

    def apply_blocker(self, rows: Sequence[ToolRow], total: int) -> str:
        self.asked.append((len(rows), total))
        return "" if len(rows) == total else ALL_OR_NONE


def _checked(qtbot: Any, service: _Service, tool: Any) -> tuple[ToolRunPage, list[Any]]:
    page, specs = open_page(qtbot, service, tool)
    page.audit_button.click()
    idle(qtbot, page, lambda: page.table.rowCount() > 0)
    return page, specs


def _why(page: ToolRunPage) -> str:
    assert page._view is not None
    return page._view.shell.bar.why_label.text()


def _keys(count: int) -> list[str]:
    return [f"track {number:04}" for number in range(count)]


@pytest.mark.parametrize("ticked", [0, 1, 3])
def test_apply_stays_off_with_the_tool_s_reason_until_every_row_is_ticked(
    qtbot: Any, ticked: int
) -> None:
    service = _Service()
    page, specs = _checked(qtbot, service, _AllOrNone())
    assert page.apply_button.isEnabled() and ALL_OR_NONE not in _why(page)

    page.set_checked(_keys(ticked))
    assert not page.apply_button.isEnabled()
    # Beside the button, in its tooltip, and for a screen reader.
    assert _why(page) == ALL_OR_NONE
    assert page.apply_button.toolTip() == ALL_OR_NONE
    assert page.apply_button.accessibleDescription() == ALL_OR_NONE

    # Whatever else starts Apply is refused with the same words, before anything is planned.
    page.apply_checked()
    assert not page.busy and page.message_label.text() == ALL_OR_NONE
    assert service.calls == ["audit"] and specs == []

    page.set_checked(_keys(4))
    page.apply_button.click()
    idle(qtbot, page, lambda: len(service.fixed) == 4)
    assert len(specs) == 1


def test_the_total_counts_the_rows_a_filter_hides(qtbot: Any) -> None:
    """Every shown row is ticked, but not every row of the result."""

    tool = _AllOrNone()
    page, _specs = _checked(qtbot, _Service(), tool)
    page.set_filter_values({"find": "track 0002"})
    assert len(page.checked_rows()) == 1
    assert tool.asked[-1] == (1, 4)
    assert not page.apply_button.isEnabled() and ALL_OR_NONE in _why(page)


def test_the_total_follows_a_write(qtbot: Any) -> None:
    """The rows a write finished are gone: the rest can be all or nothing again."""

    class _Turn(_AllOrNone):
        def apply_blocker(self, rows: Sequence[ToolRow], total: int) -> str:
            self.asked.append((len(rows), total))
            return ""

    tool = _Turn()
    page, _specs = _checked(qtbot, _Service(), tool)
    page.set_checked(_keys(1))
    page.apply_button.click()
    idle(qtbot, page, lambda: len(page.rows) == 4)
    assert tool.asked[-1] == (0, 3)


def test_what_blocked_apply_before_comes_first(qtbot: Any) -> None:
    service, blocker = _Service(), _Blocker()
    page, _specs = _checked(qtbot, service, _AllOrNone())
    page._page_write_blocker = blocker
    page.set_checked(_keys(1))

    # A window that only reads asks at the click, before the tool's own reason.
    page.apply_checked()
    assert blocker.asked == ["apply these changes"]
    assert page.message_label.text() == "This window is read-only."
    blocker.read_only = False

    # An out-of-date result.
    page._list_outdated = True
    page._update()
    assert _why(page) == labels.TOOL_PAGE_STALE_WRITE()
    page.apply_checked()
    assert page.message_label.text() == labels.TOOL_PAGE_STALE_WRITE()
    page._list_outdated = False

    # Another run.
    page.set_checked(_keys(4))
    service.gate.clear()
    page.apply_button.click()
    qtbot.waitUntil(service.planning.is_set)
    assert _why(page) == page._tool_busy_reason() != ""
    service.gate.set()
    idle(qtbot, page, lambda: len(service.fixed) == 4)


@pytest.mark.parametrize("answer", [None, ""])
def test_no_reason_is_no_blocker(qtbot: Any, answer: str | None) -> None:
    class Quiet(_LabelTool):
        key = "example_quiet"

        def apply_blocker(self, rows: Sequence[ToolRow], total: int) -> str | None:
            return answer

    service = _Service()
    plain, _ = _checked(qtbot, _Service(), _LabelTool())
    page, _specs = _checked(qtbot, service, Quiet())
    for ticked in (0, 1, 4):
        for each in (plain, page):
            each.set_checked(_keys(ticked))
        assert page.apply_button.isEnabled() == plain.apply_button.isEnabled() == bool(ticked)
        assert _why(page) == _why(plain)
    page.set_checked(_keys(1))
    page.apply_button.click()
    idle(qtbot, page, lambda: service.fixed == {"track 0000"})
