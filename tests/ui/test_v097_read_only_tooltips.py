"""0.9.7: a control that stays clickable only because this window is read-only says why.

The user guide says the clickable Undo "tooltip says why". Activity's Undo and Bulk Apply Undo
showed the reason only while unavailable, and Review's Contribute to AcoustID entry showed none.
Synthetic rows and the 0.7.80 read-only harness; nothing writes.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import Mock

from tests.ui.test_sidecar_settlement import _entry
from tests.ui.test_v097_write_access_question import _read_only

from beatneat.ui import review_messages as msg
from beatneat.ui.activity_workspace import ActivityRow, UndoState
from beatneat.ui.write_access_question import ReadOnlyReason

_WHY = "Another BeatNeat window writes the library now. Close the other window or work there."


def test_a_read_only_undo_stays_clickable_and_its_tooltip_says_why(qtbot: Any) -> None:
    entry = _entry()
    read_only = ReadOnlyReason(_WHY, "undo this change")
    row = ActivityRow(entry, Mock(), UndoState(lambda _: True, entry_blocker=lambda _e: read_only))
    qtbot.addWidget(row)
    button = row.action_button
    assert button is not None

    assert button.isEnabled() and button.toolTip() == _WHY

    # In place: writing again, the ordinary tooltip returns; another reason still disables.
    row.apply_undo(UndoState(lambda _: True, entry_blocker=lambda _e: None))
    assert button.isEnabled() and button.toolTip() == msg.HOME_SETTLE_TIP()
    row.apply_undo(UndoState(lambda _: True, entry_blocker=lambda _e: "Plex is busy."))
    assert not button.isEnabled() and button.toolTip() == "Plex is busy."
    row.apply_undo(UndoState(lambda _: True, entry_blocker=lambda _e: read_only))
    assert button.isEnabled() and button.toolTip() == _WHY


def test_contribute_to_acoustid_says_why_while_read_only(qtbot: Any, tmp_path: Any) -> None:
    window, *_rest = _read_only(qtbot, tmp_path)
    window._user_settings = window._user_settings.model_copy(
        update={"acoustid_contributions_enabled": True}
    )
    controller = window.review_selection_controller
    controller.selected_count = lambda: 1  # type: ignore[method-assign]
    action = window.review_page.acoustid_contribution_action

    controller.sync_review_menu_actions()

    reason = window.writer_lease_controller.read_only_reason_for("contribute to AcoustID")
    assert reason is not None
    assert action.isEnabled()
    assert action.toolTip() == str(reason) and action.statusTip() == str(reason)
