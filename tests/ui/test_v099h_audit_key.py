"""0.9.9: the tasks of one tool save their last check apart (``audit_key``).

Tools of one key overwrote each other's saved result. Everything here is synthetic.
"""

from __future__ import annotations

from typing import Any

import pytest
from tests.ui.test_v099a_tool_page import _LabelTool, _Service
from tests.ui.tool_pages import apply, idle, open_page

from beatneat.ui.tool_run import audit_key


class _Task(_LabelTool):
    """Synthetic: a task of the tool ``example_labels``."""

    audit_key = "example_labels_task"


@pytest.mark.parametrize(
    ("tool", "saved"), [(_LabelTool, "example_labels"), (_Task, "example_labels_task")]
)
def test_a_check_is_saved_and_counted_again_under_one_key(
    qtbot: Any, tool: type[_LabelTool], saved: str
) -> None:
    service = _Service()
    adapter = tool()
    assert audit_key(adapter) == saved  # type: ignore[arg-type]
    page, _specs = open_page(qtbot, service, adapter)
    checks: list[tuple[str, str, int]] = []
    page.audited.connect(lambda key, found, _text: checks.append(("checked", key, found)))
    page.recounted.connect(lambda key, found, _text: checks.append(("counted", key, found)))
    wrote: list[str] = []
    page.wrote.connect(wrote.append)

    page.audit_button.click()
    idle(qtbot, page, lambda: page.table.rowCount() > 0)
    assert checks == [("checked", saved, 4)]

    # A write counts the same saved check again, and an Undo too; ``wrote`` names the tool.
    apply(qtbot, page, ["track 0000"])
    assert checks[1:] == [("counted", saved, 3)] and wrote == ["example_labels"]
    page.undo_button.click()
    idle(qtbot, page, lambda: len(wrote) == 2)
    assert {key for _step, key, _found in checks} == {saved}
    assert checks[-1][2] == 4 and set(wrote) == {"example_labels"}
