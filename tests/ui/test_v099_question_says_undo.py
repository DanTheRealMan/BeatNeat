"""0.9.9: the question before a write shows "Can be undone" beside its chip.

Before, only "No Undo" was said in view; that a change has an Undo was inside the folded "How
this is done". Everything is synthetic.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel
from tests.ui.test_v099a_tool_page import _LabelTool, _Service
from tests.ui.tool_pages import apply, idle, open_page

from beatneat.automation.audio_leveling_operations import LevelingItem
from beatneat.domain.audio_leveling import GainMethod, LevelingMethod, LevelingOptions
from beatneat.ui import leveling_workbench, tempo_key_workbench
from beatneat.ui.leveling_workbench import LevelingWorkbench
from beatneat.ui.tool_model import ToolRow
from beatneat.ui.write_confirmation import StructuredWriteDialog, WriteConfirmationSpec


def _shown(qtbot: Any, spec: WriteConfirmationSpec) -> tuple[StructuredWriteDialog, list[str]]:
    dialog = StructuredWriteDialog(spec)
    qtbot.addWidget(dialog)
    dialog.show()
    return dialog, [label.text() for label in dialog.findChildren(QLabel) if label.isVisible()]


def test_the_badge_is_in_view_and_says_how(qtbot: Any) -> None:
    spec = WriteConfirmationSpec(
        "Write 2 files",
        "Two labels change.",
        (),
        ("Check each file.",),
        reversibility="Undo puts the labels back.",
        can_undo=True,
    )
    dialog, shown = _shown(qtbot, spec)
    chip = dialog.panel.undo_chip
    assert chip is not None and "Can be undone" in shown
    assert chip.toolTip() == chip.accessibleDescription() == "Undo puts the labels back."
    assert abs(chip.geometry().center().y() - dialog.panel.chip.geometry().center().y()) <= 2
    # Whatever has no Undo never has the badge.
    _dialog, shown = _shown(qtbot, replace(spec, no_undo=True))
    assert "Can be undone" not in shown and "Undo puts the labels back." in shown
    _dialog, shown = _shown(qtbot, replace(spec, can_undo=False))
    assert "Can be undone" not in shown


class _Tool(_LabelTool):
    """Synthetic: every row says the same about its Undo."""

    kind = "undo"

    def undo_kind(self, _row: ToolRow) -> str:
        return self.kind


@pytest.mark.parametrize(
    ("kind", "badge"),
    [("undo", True), ("undo_here", True), ("some_undo", False), ("no_undo", False)],
)
def test_the_shared_page_knows_it_from_the_rows(qtbot: Any, kind: str, badge: bool) -> None:
    tool = _Tool()
    tool.kind = kind
    page, specs = open_page(qtbot, _Service(), tool)
    page.audit_button.click()
    idle(qtbot, page, lambda: page.table.rowCount() > 0)
    apply(qtbot, page, [row.key for row in page.rows if row.selectable])
    assert specs[-1].can_undo is badge


def test_leveling_and_measuring_name_what_stays(tmp_path: Path) -> None:
    named = ("audio", "all other tags", "cover art", "file names")

    def leveling(*methods: GainMethod) -> WriteConfirmationSpec:
        options = LevelingOptions(method=LevelingMethod.MP3)
        items = [
            LevelingItem(
                source=tmp_path / f"{number}.mp3",
                status="ready",
                gain_method=method,
                track_gain_db=-3.0,
                applied_gain_db=None if method is GainMethod.TAGS else -3.0103,
            )
            for number, method in enumerate(methods)
        ]
        rows = [LevelingWorkbench._row(item, options, "ready").data for item in items]
        return leveling_workbench._question(rows, {})

    tags = leveling(GainMethod.TAGS)
    assert tags.can_undo and tags.unchanged == named
    # A change of the audio itself protects only the other songs.
    gain = leveling(GainMethod.TAGS, GainMethod.MP3_FRAME_GAIN)
    assert gain.can_undo and gain.unchanged == ("The sound of every other song",)

    tempo = tempo_key_workbench._question([], {}, 0)
    assert tempo.can_undo and tempo.unchanged == named
