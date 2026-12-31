"""0.9.8 (part F1, items handed over by part F2): the shared tool page's words fit each tool.

A2: "Audit reads your files (and Plex); it never writes." was said of tools whose audit stores
what it finds (the integrity audit, a repair's check). A9: the empty results mentioned Plex on
tools that never read it, and spoke of an audit while a repair had nothing to audit. A12: the
step rail showed an Undo step for Compare with backup copies, whose restore has no Undo. T3:
"Give back…" of Approvals put back by a failed Apply ended in "Apply cancelled".

Everything is synthetic: fake tools and services.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

import pytest
from tests.ui.tool_pages import audit, open_page, preview

from beatneat.ui import review_messages as msg
from beatneat.ui.backup_compare_tool import BackupCompareTool
from beatneat.ui.tool_run import (
    STEP_NAMES,
    ApplyOutcome,
    AuditOutcome,
    PreviewOutcome,
    ToolRow,
    step_names,
)
from beatneat.ui.tool_steps import PAGE_STEP_NAMES
from beatneat.ui.write_confirmation import WriteConfirmationSpec


class _Tool:
    key = "example_tool"
    name = "Example tool"
    description = "Select 1 to 256 tracks in Library, then reopen the tool."
    help_topic = "tools"
    columns = ("Name",)
    why_column = "Why"
    noun = "file"
    cancellable = False
    has_full_tool = False

    def __init__(self, **declared: Any) -> None:
        for name, value in declared.items():
            setattr(self, name, value)

    def audit(self, service: Any, progress: Any, is_cancelled: Callable[[], bool]) -> Any:
        rows = (ToolRow("a", ("Example",), "why"),)
        return AuditOutcome(rows=rows, headline="1 file", read_note="", found=1)

    def preview(self, service: Any, rows: Sequence[ToolRow]) -> PreviewOutcome:
        spec = WriteConfirmationSpec(title="Give back", summary="", rows=(), steps=("Do.",))
        return PreviewOutcome(spec, len(rows), "Ready.")

    def apply(self, service: Any, preview: PreviewOutcome, progress: Any) -> ApplyOutcome:
        return ApplyOutcome("Done.", None)


def test_no_tool_says_it_reads_plex_unless_asked() -> None:
    for message in (
        msg.TOOL_RUN_AUDIT_TIP,
        msg.TOOL_RUN_AUDIT_NOTE,
        msg.TOOL_RUN_RUN_NOTE,
        msg.TOOL_RUN_EMPTY_READ,
        msg.TOOL_RUN_EMPTY_WRITE,
    ):
        assert "Plex" not in message.text


@pytest.mark.parametrize("writes", [True, False])
def test_an_audit_that_keeps_its_findings_does_not_say_it_never_writes(
    qtbot: Any, writes: bool
) -> None:
    page, _specs = open_page(qtbot, object(), _Tool(audit_uses_writer=True, writes=writes))

    for text in (page.note_label.text(), page.audit_button.toolTip(), page._empty_text()):
        assert "never writes" not in text and "nothing is written" not in text
        assert "keep" in text
    assert "changes no file" in page.note_label.text()

    page, _specs = open_page(qtbot, object(), _Tool(writes=writes))
    assert "never writes" in page.note_label.text()


def test_a_tool_with_nothing_to_audit_says_what_to_do(qtbot: Any) -> None:
    page, _specs = open_page(qtbot, object(), _Tool(audit_available=False))
    assert page._empty_text() == "Select 1 to 256 tracks in Library, then reopen the tool."


def test_a_change_without_undo_has_no_undo_step(qtbot: Any) -> None:
    assert step_names(writes=True, undo=False) == STEP_NAMES[:4]
    page, _specs = open_page(qtbot, object(), _Tool(has_undo=False))
    assert page.steps.names == STEP_NAMES[:4]
    page, _specs = open_page(qtbot, object(), _Tool())
    assert page.steps.names == STEP_NAMES
    # 0.9.10: a restore from backup copies has its own Undo now, on the redesigned page.
    page, _specs = open_page(qtbot, object(), BackupCompareTool())
    assert page.steps.names == PAGE_STEP_NAMES and "undo_here" in BackupCompareTool.touches


def test_a_declined_button_named_for_its_action_is_not_called_apply(qtbot: Any) -> None:
    page, _specs = open_page(
        qtbot,
        object(),
        _Tool(apply_kind="change", apply_text="Give back…"),
        confirm=lambda _s: False,
    )
    audit(qtbot, page, 1)
    preview(qtbot, page)

    page.apply()

    assert page.message_label.text() == msg.TOOL_RUN_CANCELLED()
    assert "Apply" not in page.message_label.text()
