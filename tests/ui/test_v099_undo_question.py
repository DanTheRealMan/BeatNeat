"""0.9.9: the question before an Undo lists what goes back, or has no list at all.

Fourteen Undo questions showed an empty list that said "No change matches.", as if a search had
found nothing. Everything is synthetic.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel
from tests.ui.test_v099a_tool_page import _LabelTool, _Service
from tests.ui.tool_pages import apply, idle, open_page

from beatneat.ui.apply_summary_view import ChangeList
from beatneat.ui.tool_model import ApplyOutcome
from beatneat.ui.write_confirmation import (
    ChangeRow,
    StructuredWriteDialog,
    WriteConfirmationSpec,
)

_ASKED = (
    ChangeRow("01 Tide Pool.mp3", "Artist", "Glass Harbour", "Glass Harbor", tooltip="a → b"),
    ChangeRow("01 Tide Pool.mp3", "Composer", None, "Ida Quill"),
    ChangeRow("02 Low Lamp.mp3", "Comment", "An old note", None),
    # Plex joins two artists: no file or item of its own, and no Undo.
    ChangeRow("", "Artist in Plex", "Glass Harbour · 2 songs", "Glass Harbor", kind="other"),
)
_BACK = (
    ("01 Tide Pool.mp3", "Artist", "Glass Harbor", "Glass Harbour"),
    ("01 Tide Pool.mp3", "Composer", "Ida Quill", "As before the write"),
    ("02 Low Lamp.mp3", "Comment", None, "An old note"),
)


@pytest.mark.parametrize("details", [True, False])
def test_a_question_without_rows_shows_no_list_and_no_failed_search(
    qtbot: Any, details: bool
) -> None:
    spec = WriteConfirmationSpec(
        "Undo 3 files",
        "Each file goes back to its verified backup.",
        (),
        ("Check each file.",),
        confirm_label="Undo 3 files",
        show_details=details,
    )
    dialog = StructuredWriteDialog(spec)
    qtbot.addWidget(dialog)
    dialog.show()
    assert not dialog.findChildren(ChangeList) and dialog.panel.change_list is None
    assert dialog.panel.table.isHidden() and dialog.panel.confirm_button.isEnabled()
    shown = [label.text() for label in dialog.findChildren(QLabel) if label.isVisible()]
    assert "Each file goes back to its verified backup." in shown
    said = " ".join((*shown, dialog.panel.accessibleDescription(), spec.plain_text()))
    assert "No change matches" not in said and "No tag or path changes" not in said


class _Tool(_LabelTool):
    """Synthetic: its Undo question names no change; the page knows them."""

    asked = _ASKED
    problems: tuple[str, ...] = ()
    count: int | None = None

    def preview(self, *args: Any, **kwargs: Any) -> Any:
        plan = super().preview(*args, **kwargs)
        return replace(plan, spec=replace(plan.spec, rows=self.asked))

    def apply(self, *args: Any, **kwargs: Any) -> ApplyOutcome:
        done = super().apply(*args, **kwargs)
        count = done.count if self.count is None else self.count
        return replace(done, problems=self.problems, count=count)


def _undo_rows(qtbot: Any, tool: _Tool) -> tuple[ChangeRow, ...]:
    page, specs = open_page(qtbot, _Service(), tool)
    page.audit_button.click()
    idle(qtbot, page, lambda: page.table.rowCount() > 0)
    apply(qtbot, page)
    before = len(specs)
    page.undo_button.click()
    idle(qtbot, page)
    assert len(specs) == before + 1
    return specs[-1].rows


def test_undo_lists_the_confirmed_changes_turned_round(qtbot: Any) -> None:
    rows = _undo_rows(qtbot, _Tool())
    assert tuple((row.track, row.field, row.before, row.after) for row in rows) == _BACK
    assert not any(row.tooltip for row in rows), "a path that says old → new would be wrong here"


def test_undo_lists_nothing_it_is_not_sure_of(qtbot: Any) -> None:
    refused = _Tool()
    refused.problems = ("02 Low Lamp.mp3 changed since the check.",)
    assert _undo_rows(qtbot, refused) == ()
    fewer = _Tool()
    fewer.count = 1
    assert _undo_rows(qtbot, fewer) == ()


def test_the_tool_s_own_list_stays(qtbot: Any) -> None:
    class _Own(_Tool):
        def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
            return replace(super().undo_spec(outcome), rows=(_ASKED[0],))

    assert _undo_rows(qtbot, _Own()) == (_ASKED[0],)
